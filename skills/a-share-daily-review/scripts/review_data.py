#!/usr/bin/env python3
"""Fetch and validate the historical funds and board-leader inputs for an A-share review.

The network boundary is deliberately small (``HttpTransport``). All normalization,
coverage checks and leader selection run against ordinary Python values.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import re
import sys
import time
from pathlib import Path
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse, urlunparse, parse_qsl
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


EASTMONEY_FLOW_URL = "https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get"
EASTMONEY_MEMBERS_URL = "https://push2.eastmoney.com/api/qt/clist/get"
EASTMONEY_POPULARITY_URL = "https://emappdata.eastmoney.com/stockrank/getAllCurrentList"
EASTMONEY_POPULARITY_SOURCE = "东方财富人气榜前100"
SINA_FLOW_URL = "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/MoneyFlow.ssl_qsfx_zjlrqs"
EASTMONEY_MEMBER_FIELDS = "f2,f3,f6,f12,f13,f14,f20,f21,f62,f109,f124,f160,f164,f165,f174,f175,f184"
EASTMONEY_MEMBER_SOURCE = "东方财富"
EASTMONEY_MEMBER_FLOW_DEFINITION = "f62=1d, f164=5d, f174=10d main flow, CNY yuan"
EASTMONEY_MEMBER_UNIT = "CNY yuan"
SHANGHAI = ZoneInfo("Asia/Shanghai")
MAX_ATTEMPTS = 3
MAX_MEMBER_PAGES = 100


class DataValidationError(ValueError):
    """Raised when source data cannot safely support a normalized result."""


class PermanentHTTPError(RuntimeError):
    """A non-retryable HTTP response such as a parameter or authorization error."""


class HttpResponse(Protocol):
    status: int
    text: str
    url: str


class HttpTransport(Protocol):
    """Project-owned HTTP seam; tests replace only this third-party boundary."""

    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        timeout: float = 20,
    ) -> HttpResponse: ...


class UrlLibTransport:
    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        timeout: float = 20,
    ) -> HttpResponse:
        if params:
            query = urlencode(params, doseq=True)
            url = f"{url}{'&' if '?' in url else '?'}{query}"
        data = None
        headers = {"User-Agent": "Mozilla/5.0 AShareReview/1.0"}
        if json_body is not None:
            data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(url, data=data, headers=headers, method=method.upper())
        try:
            with urlopen(request, timeout=timeout) as response:
                body = response.read().decode("utf-8", errors="replace")
                return _SimpleResponse(response.status, body, response.geturl())
        except HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            return _SimpleResponse(exc.code, body, exc.geturl())
        except URLError as exc:
            raise OSError(str(exc.reason)) from exc


class _SimpleResponse:
    def __init__(self, status: int, text: str, url: str):
        self.status = status
        self.text = text
        self.url = url


def _now_iso() -> str:
    return dt.datetime.now(SHANGHAI).isoformat(timespec="seconds")


def _safe_slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_.") or "request"


def _redact_url(url: str) -> str:
    parsed = urlparse(url)
    secret_names = {"token", "access_token", "api_key", "apikey", "key", "secret", "authorization"}
    query = [(key, "REDACTED" if key.lower() in secret_names else value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)]
    return urlunparse(parsed._replace(query=urlencode(query)))


def _safe_body(body: Any) -> Any:
    if isinstance(body, dict):
        secret_names = {"token", "access_token", "api_key", "apikey", "key", "secret", "authorization"}
        return {key: "REDACTED" if key.lower() in secret_names else _safe_body(value) for key, value in body.items()}
    if isinstance(body, list):
        return [_safe_body(value) for value in body]
    return body


class RequestRecorder:
    """Fetch JSON through a transport, saving every raw attempt and its metadata."""

    def __init__(
        self,
        out_dir: Path,
        transport: HttpTransport,
        *,
        endpoint_base_url: str | None = None,
        as_of: str | None = None,
    ):
        self.raw_dir = out_dir / "raw"
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.transport = transport
        self.endpoint_base_url = endpoint_base_url.rstrip("/") if endpoint_base_url else None
        self.as_of = as_of
        self.requests: list[dict[str, Any]] = []

    def _url(self, url: str) -> str:
        if not self.endpoint_base_url:
            return url
        parsed = urlparse(url)
        base = urlparse(self.endpoint_base_url)
        return urlunparse((base.scheme, base.netloc, parsed.path, "", "", ""))

    def get_json(self, name: str, url: str, params: dict[str, Any]) -> Any:
        return self._request_json(name, "GET", url, params=params)

    def post_json(self, name: str, url: str, body: dict[str, Any]) -> Any:
        return self._request_json(name, "POST", url, json_body=body)

    def _request_json(self, name: str, method: str, url: str, *, params=None, json_body=None) -> Any:
        slug = _safe_slug(name)
        safe_request_body = _safe_body(json_body)
        base_metadata = {
            "request_name": name,
            "method": method,
            "source_url": _redact_url(url),
            "source": urlparse(url).hostname,
            "params": _safe_body(params or {}),
            "json_body": safe_request_body,
            "timezone": "Asia/Shanghai",
            "data_date_requested": self.as_of,
            "as_of": self.as_of,
            "unit": "CNY yuan; rate fields are provider-native unless normalized",
        }
        last_error = "unknown error"
        for attempt in range(MAX_ATTEMPTS):
            started = _now_iso()
            raw_path = self.raw_dir / f"{slug}-attempt{attempt + 1}.json"
            metadata_path = self.raw_dir / f"{slug}-attempt{attempt + 1}.meta.json"
            try:
                response = self.transport.request(
                    method,
                    self._url(url),
                    params=params,
                    json_body=json_body,
                    timeout=20,
                )
                raw_path.write_text(response.text, encoding="utf-8")
                request_url = _redact_url(response.url)
                status = int(response.status)
                metadata = {
                    **base_metadata,
                    "attempt": attempt + 1,
                    "fetched_at": started,
                    "response_url": request_url,
                    "http_status": status,
                    "raw_file": str(raw_path.relative_to(self.raw_dir.parent)),
                }
                if not 200 <= status < 300:
                    last_error = f"HTTP {status} for {name}"
                    metadata.update(status="http_error", error=last_error)
                    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
                    self.requests.append(metadata)
                    if status < 500 and status != 429:
                        raise PermanentHTTPError(last_error)
                    if attempt < MAX_ATTEMPTS - 1:
                        time.sleep(0.2 * (attempt + 1))
                        continue
                    break
                try:
                    data = json.loads(response.text)
                except json.JSONDecodeError as exc:
                    last_error = f"invalid JSON for {name}: {exc}"
                    metadata.update(status="invalid_json", error=last_error)
                    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
                    self.requests.append(metadata)
                    if attempt < MAX_ATTEMPTS - 1:
                        time.sleep(0.2 * (attempt + 1))
                        continue
                    break
                metadata["response_shape"] = _response_shape(data)
                metadata["status"] = "ok"
                metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
                self.requests.append(metadata)
                return data
            except PermanentHTTPError:
                raise
            except Exception as exc:  # network exceptions are the only non-HTTP retry path
                last_error = f"{type(exc).__name__}: {exc}"
                metadata = {
                    **base_metadata,
                    "attempt": attempt + 1,
                    "fetched_at": started,
                    "status": "request_error",
                    "error": last_error,
                }
                metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
                self.requests.append(metadata)
                if attempt < MAX_ATTEMPTS - 1:
                    time.sleep(0.2 * (attempt + 1))
        raise RuntimeError(last_error)


def _response_shape(data: Any) -> dict[str, Any]:
    if isinstance(data, list):
        return {"type": "list", "row_count": len(data)}
    if isinstance(data, dict):
        shape = {"type": "object", "top_level_keys": sorted(data.keys())}
        payload = data.get("data")
        if isinstance(payload, list):
            shape["row_count"] = len(payload)
        elif isinstance(payload, dict):
            if isinstance(payload.get("klines"), list):
                shape["row_count"] = len(payload["klines"])
            elif isinstance(payload.get("diff"), list):
                shape["row_count"] = len(payload["diff"])
            if payload.get("total") is not None:
                shape["provider_total"] = payload["total"]
        return shape
    return {"type": type(data).__name__}


def _number(value: Any, *, field: str) -> float | None:
    if value is None or value == "" or value == "-":
        return None
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise DataValidationError(f"invalid numeric field {field}: {value!r}") from exc
    if not math.isfinite(result):
        raise DataValidationError(f"non-finite numeric field {field}")
    return result


def decode_change_type(event: dict[str, Any]) -> str:
    """Decode Eastmoney event direction from `t`; `m` is not a buy/sell code."""
    type_code = event.get("t")
    known = {8193: "大笔买入", 8194: "大笔卖出"}
    try:
        parsed = int(type_code)
    except (TypeError, ValueError):
        return f"未知异动类型({type_code})"
    return known.get(parsed, f"未知异动类型({parsed})")


def normalize_fund_klines(
    klines: list[str],
    as_of: str,
    *,
    code: str,
    name: str,
    kind: str,
    source: str = "eastmoney",
) -> list[dict[str, Any]]:
    """Normalize Eastmoney f51..f65 rows, keeping only rows on or before D."""
    if source != "eastmoney":
        raise DataValidationError("Eastmoney kline layout cannot be relabeled as another provider")
    normalized = []
    source_dates = []
    for raw in klines:
        fields = raw.split(",") if isinstance(raw, str) else raw
        if len(fields) < 13:
            raise DataValidationError(f"fund kline has {len(fields)} fields; expected at least 13")
        day = str(fields[0])[:10]
        _parse_day(day)
        source_dates.append(day)
        if day > as_of:
            continue
        main = _number(fields[1], field="f52 main_net")
        large = _number(fields[4], field="f55 large_net")
        super_flow = _number(fields[5], field="f56 super_net")
        if main is None or large is None or super_flow is None:
            raise DataValidationError(f"missing main/large/super flow for {code} on {day}")
        if abs(main - large - super_flow) > max(0.1, abs(main) * 1e-9):
            raise DataValidationError(f"main_net != large_net + super_net for {code} on {day}")
        normalized.append(
            {
                "code": str(code).zfill(6),
                "name": name,
                "kind": kind,
                "date": day,
                "main_net_yuan": main,
                "small_net_yuan": _number(fields[2], field="f53 small_net"),
                "medium_net_yuan": _number(fields[3], field="f54 medium_net"),
                "large_net_yuan": large,
                "super_net_yuan": super_flow,
                "main_net_pct": _number(fields[6], field="f57 main_pct"),
                "small_net_pct": _number(fields[7], field="f58 small_pct"),
                "medium_net_pct": _number(fields[8], field="f59 medium_pct"),
                "large_net_pct": _number(fields[9], field="f60 large_pct"),
                "super_net_pct": _number(fields[10], field="f61 super_pct"),
                "close": _number(fields[11], field="f62 close"),
                "change_pct": _number(fields[12], field="f63 change_pct"),
                "source": "东方财富",
                "flow_definition": "main_net = large_net + super_net; Eastmoney f52, CNY yuan",
            }
        )
    _assert_monotonic_source_dates(source_dates, code)
    return _sort_and_deduplicate_daily(normalized, code)


def normalize_sina_funds(
    data: list[dict[str, Any]], as_of: str, *, code: str, name: str
) -> list[dict[str, Any]]:
    """Normalize Sina's independent >=CNY 1m large-order main-flow series."""
    normalized = []
    source_dates = []
    for item in data:
        day = str(item.get("opendate", ""))[:10]
        _parse_day(day)
        source_dates.append(day)
        if day > as_of:
            continue
        main = _number(item.get("r0_net"), field="r0_net")
        if main is None:
            raise DataValidationError(f"missing Sina r0_net for {code} on {day}")
        change_ratio = _number(item.get("changeratio"), field="changeratio")
        ratio = _number(item.get("r0_ratio"), field="r0_ratio")
        normalized.append(
            {
                "code": str(code).zfill(6),
                "name": name,
                "kind": "stock",
                "date": day,
                "main_net_yuan": main,
                "main_net_pct": ratio * 100 if ratio is not None else None,
                "close": _number(item.get("trade"), field="trade"),
                "change_pct": change_ratio * 100 if change_ratio is not None else None,
                "source": "新浪",
                "flow_definition": "r0_net: Sina large-order net flow for single orders >= CNY 1,000,000; CNY yuan",
            }
        )
    _assert_monotonic_source_dates(source_dates, code)
    return _sort_and_deduplicate_daily(normalized, code)


def _assert_monotonic_source_dates(dates: list[str], code: str) -> None:
    direction = 0
    for previous, current in zip(dates, dates[1:]):
        step = (current > previous) - (current < previous)
        if step == 0:
            continue
        if direction and direction != step:
            raise DataValidationError(f"source dates are not monotonically sorted for {code}")
        direction = step


def _sort_and_deduplicate_daily(rows: list[dict[str, Any]], code: str) -> list[dict[str, Any]]:
    by_day: dict[str, dict[str, Any]] = {}
    for row in rows:
        day = row["date"]
        previous = by_day.get(day)
        if previous is not None and previous != row:
            raise DataValidationError(f"conflicting duplicate daily row for {code} on {day}")
        by_day[day] = row
    return [by_day[day] for day in sorted(by_day)]


def _parse_day(value: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise DataValidationError(f"invalid ISO date: {value!r}") from exc


def summarize_daily_rows(
    rows: list[dict[str, Any]], as_of: str, trade_dates: list[str] | None
) -> dict[str, Any]:
    """Aggregate one provider's dated daily observations; never fill missing sessions."""
    target = _parse_day(as_of).isoformat()
    normalized = _sort_and_deduplicate_daily(rows, "series")
    source_definitions = {(row.get("source"), row.get("flow_definition")) for row in normalized}
    if len(source_definitions) > 1:
        raise DataValidationError("a daily flow series cannot mix providers or flow definitions")
    for row in normalized:
        if "main_net_yuan" not in row or row["main_net_yuan"] is None:
            raise DataValidationError("daily main_net_yuan is required; aggregate period fields are not daily flows")
        if any(key in row for key in ("main_net_5d_cny", "main_net_10d_cny")):
            raise DataValidationError("period aggregate fields cannot be treated as daily observations")
    by_day = {row["date"]: row for row in normalized if row["date"] <= target}
    latest = by_day.get(target)
    calendar = sorted({_parse_day(day).isoformat() for day in trade_dates or [] if day <= target})
    calendar_has_target = target in calendar
    result: dict[str, Any] = {
        "main_net_today_yuan": latest["main_net_yuan"] if latest else None,
        "today_present": latest is not None,
        "calendar_available": bool(calendar),
        "as_of_is_trading_day": calendar_has_target,
        "main_net_5d_yuan": None,
        "main_net_10d_yuan": None,
        "positive_days_5d": None,
        "negative_days_5d": None,
        "positive_days_10d": None,
        "negative_days_10d": None,
    }
    for window in (5, 10):
        expected = calendar[-window:] if len(calendar) >= window and calendar_has_target else []
        present = [day for day in expected if day in by_day]
        complete = len(expected) == window and len(present) == window
        result[f"expected_days_{window}d"] = len(expected)
        result[f"available_days_{window}d"] = len(present)
        result[f"window_{window}d_complete"] = complete
        if complete:
            values = [by_day[day]["main_net_yuan"] for day in expected]
            result[f"main_net_{window}d_yuan"] = sum(values)
            result[f"positive_days_{window}d"] = sum(value > 0 for value in values)
            result[f"negative_days_{window}d"] = sum(value < 0 for value in values)
    return result


def validate_member_coverage(expected_total: int | None, rows: list[dict[str, Any]]) -> dict[str, Any]:
    codes = [str(row.get("code", "")) for row in rows]
    unique = set(codes)
    complete = (
        isinstance(expected_total, int)
        and expected_total >= 0
        and len(rows) == expected_total
        and len(unique) == expected_total
        and all(re.fullmatch(r"\d{6}", code) for code in codes)
    )
    return {
        "expected_total": expected_total,
        "retrieved_rows": len(rows),
        "unique_codes": len(unique),
        "complete": complete,
        "reason": None if complete else "row count and unique six-digit code count must both equal provider total",
    }


def aggregate_fixed_member_basket(
    rows: list[dict[str, Any]], expected_total: int | None
) -> dict[str, Any]:
    """Aggregate rolling fund fields for the complete member set observed on D.

    This is a fixed-D composition view, not a historical official board series.
    The 10d minus 5d value is only the prior five-session cumulative amount; it
    cannot produce daily positive/negative counts.
    """
    coverage = validate_member_coverage(expected_total, rows)
    required = ("main_net_1d_cny", "main_net_5d_cny", "main_net_10d_cny")
    field_complete = all(all(_number(row.get(field), field=field) is not None for field in required) for row in rows)
    flow_contract_complete = bool(rows) and all(
        row.get("source") == EASTMONEY_MEMBER_SOURCE
        and row.get("main_flow_field_definition") == EASTMONEY_MEMBER_FLOW_DEFINITION
        and row.get("unit") == EASTMONEY_MEMBER_UNIT
        for row in rows
    )
    complete = coverage["complete"] and field_complete and flow_contract_complete
    result: dict[str, Any] = {
        "complete": complete,
        "composition_basis": "fixed_at_D",
        "series_kind": "current_members_aggregate",
        "official_board_history": False,
        "source": "东方财富板块成分股" if flow_contract_complete else None,
        "member_source": EASTMONEY_MEMBER_SOURCE if flow_contract_complete else None,
        "member_flow_field_definition": EASTMONEY_MEMBER_FLOW_DEFINITION if flow_contract_complete else None,
        "unit": EASTMONEY_MEMBER_UNIT if flow_contract_complete else None,
        "flow_definition": "sum member main-flow amounts in CNY; f62/f164/f174 meanings are 1d/5d/10d",
        "expected_members": expected_total,
        "available_members": len(rows),
        "positive_member_ratio_5d": None,
        "negative_member_ratio_5d": None,
        "positive_member_ratio_10d": None,
        "negative_member_ratio_10d": None,
        "daily_concentration_hhi": None,
        "main_net_1d_cny": None,
        "main_net_5d_cny": None,
        "main_net_10d_cny": None,
        "main_net_previous_5d_cny": None,
        "positive_days_5d": None,
        "negative_days_5d": None,
        "positive_days_10d": None,
        "negative_days_10d": None,
    }
    if not complete:
        result["reason"] = "all expected unique members, CNY 1d/5d/10d values, and the validated Eastmoney flow contract are required"
        return result
    for field in required:
        values = [float(row[field]) for row in rows]
        result[field] = sum(values)
        window = field.removeprefix("main_net_").removesuffix("_cny")
        result[f"positive_members_{window}"] = sum(value > 0 for value in values)
        result[f"negative_members_{window}"] = sum(value < 0 for value in values)
        result[f"positive_member_ratio_{window}"] = result[f"positive_members_{window}"] / len(rows)
        result[f"negative_member_ratio_{window}"] = result[f"negative_members_{window}"] / len(rows)
    result["main_net_previous_5d_cny"] = result["main_net_10d_cny"] - result["main_net_5d_cny"]
    absolute_total = sum(abs(float(row["main_net_1d_cny"])) for row in rows)
    result["daily_concentration_hhi"] = (
        sum((abs(float(row["main_net_1d_cny"])) / absolute_total) ** 2 for row in rows)
        if absolute_total
        else None
    )
    result["previous_5d_definition"] = "10d rolling aggregate minus latest 5d rolling aggregate; cumulative period amount only"
    result["concentration_definition"] = "HHI of absolute 1d member net-flow shares; null when all member flows are zero"
    return result


def select_board_leaders(
    rows: list[dict[str, Any]], *, board_complete: bool, popularity_available: bool
) -> dict[str, Any]:
    """Select up to three unique, fully observed popularity/return/flow representatives."""
    required = ("pct_1d", "pct_5d", "amount_cny", "main_net_1d_cny", "main_net_5d_cny")
    eligible = [
        row for row in rows
        if all(_number(row.get(field), field=field) is not None for field in required)
    ]
    if not board_complete or len(eligible) != len(rows) or not rows:
        return {
            "leaders": [],
            "roles_complete": False,
            "board_rankings_complete": False,
            "popularity_is_top100_truncated": popularity_available,
            "reason": "full board coverage and ranking fields are required before selecting leaders",
        }

    def code(row: dict[str, Any]) -> str:
        return str(row["code"]).zfill(6)

    ordered = sorted(eligible, key=lambda row: (float(row["pct_5d"]), float(row["pct_1d"]), -float(row["amount_cny"])), reverse=True)
    popularity_rows = [row for row in eligible if _number(row.get("popularity_rank_top100"), field="popularity_rank_top100") is not None]
    selected: list[dict[str, Any]] = []
    by_code: dict[str, dict[str, Any]] = {}

    def add(row: dict[str, Any], role: str) -> bool:
        key = code(row)
        existing = by_code.get(key)
        if existing:
            if role not in existing["roles"]:
                existing["roles"].append(role)
            return False
        if len(selected) >= 3:
            return False
        copied = dict(row)
        copied["code"] = key
        copied["roles"] = [role]
        by_code[key] = copied
        selected.append(copied)
        return True

    if popularity_available and popularity_rows:
        hot = min(popularity_rows, key=lambda row: float(row["popularity_rank_top100"]))
        add(hot, "人气龙头")

    # Merge a shared role onto the existing leader, then continue down that
    # verified ranking to reserve a distinct slot for the next name.
    if ordered:
        top = ordered[0]
        if code(top) in by_code:
            add(top, "领涨龙头")
            for row in ordered[1:]:
                if code(row) not in by_code:
                    add(row, "领涨顺延")
                    break
        else:
            add(top, "领涨龙头")

    flow_ordered = sorted(eligible, key=lambda row: (float(row["main_net_5d_cny"]), float(row["main_net_1d_cny"]), float(row["amount_cny"])), reverse=True)
    if flow_ordered:
        top = flow_ordered[0]
        if code(top) in by_code:
            add(top, "资金核心")
            for row in flow_ordered[1:]:
                if code(row) not in by_code:
                    add(row, "资金核心顺延")
                    break
        else:
            add(top, "资金核心")

    # A role can overlap with a different leading candidate. Fill a distinct
    # third slot from the verified return ranking without inventing a new role.
    if len(selected) < 3:
        for row in ordered:
            if code(row) not in by_code:
                add(row, "领涨候选")
                break
    roles = {role for row in selected for role in row["roles"]}
    roles_complete = {"人气龙头", "领涨龙头", "资金核心"}.issubset(roles)
    return {
        "leaders": selected[:3],
        "roles_complete": roles_complete,
        "board_rankings_complete": True,
        "popularity_is_top100_truncated": popularity_available,
        "popularity_intersection_count": len(popularity_rows),
        "reason": None if roles_complete else "popularity/leader/core roles could not all be represented from verified data",
    }


def load_trade_dates(path: str | None) -> list[str] | None:
    if not path:
        return None
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, list):
        values = raw
    elif isinstance(raw, dict):
        values = raw.get("trade_dates", raw.get("sessions", raw.get("data")))
    else:
        values = None
    if not isinstance(values, list):
        raise DataValidationError("calendar JSON must be a date list or contain trade_dates/sessions/data")
    dates = []
    for item in values:
        value = (item.get("date", item.get("trade_date")) if isinstance(item, dict) else item)
        if value is None or value == "":
            continue
        dates.append(_normalize_market_date(value, field="calendar date"))
    result = sorted(set(dates))
    if not result:
        raise DataValidationError("calendar JSON contains no usable trading dates")
    return result


def _normalize_market_date(value: Any, *, field: str) -> str:
    """Parse a date or ISO timestamp and return its Asia/Shanghai calendar day."""
    if isinstance(value, dt.datetime):
        timestamp = value
    elif isinstance(value, dt.date):
        return value.isoformat()
    else:
        text = str(value).strip()
        try:
            return dt.date.fromisoformat(text).isoformat()
        except ValueError:
            try:
                timestamp = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError as exc:
                raise DataValidationError(f"invalid {field}: {value!r}") from exc
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=SHANGHAI)
    return timestamp.astimezone(SHANGHAI).date().isoformat()


def _extract_payload(response: Any, label: str) -> Any:
    if not isinstance(response, dict) or response.get("rc", 0) not in (0, "0"):
        raise DataValidationError(f"{label}: provider response rc indicates failure")
    if "data" not in response or response["data"] is None:
        raise DataValidationError(f"{label}: response contains no data payload")
    return response["data"]


def _stock_secid(code: str) -> str:
    if not re.fullmatch(r"\d{6}", code):
        raise DataValidationError(f"stock code must be exactly six digits: {code!r}")
    # Eastmoney market 1 denotes Shanghai; Shenzhen and Beijing use market 0.
    market = "1" if code.startswith("6") else "0"
    return f"{market}.{code}"


def _fetch_eastmoney_funds(recorder: RequestRecorder, code: str, name: str, kind: str, as_of: str):
    secid = f"90.{code}" if kind == "board" else _stock_secid(code)
    params = {
        "lmt": 30,
        "klt": 101,
        "secid": secid,
        "fields1": "f1,f2,f3,f7",
        "fields2": ",".join(f"f{n}" for n in range(51, 66)),
    }
    data = _extract_payload(recorder.get_json(f"flow-{code}", EASTMONEY_FLOW_URL, params), f"flow {code}")
    klines = data.get("klines") if isinstance(data, dict) else None
    if not isinstance(klines, list) or not klines:
        raise DataValidationError(f"flow {code}: empty kline table")
    returned_name = data.get("name") if isinstance(data, dict) else None
    rows = normalize_fund_klines(klines, as_of, code=code, name=returned_name or name, kind=kind)
    if not rows:
        raise DataValidationError(f"flow {code}: no observations on or before {as_of}")
    return rows


def _sina_symbol(code: str) -> str:
    if not re.fullmatch(r"\d{6}", code):
        raise DataValidationError(f"stock code must be exactly six digits: {code!r}")
    if code.startswith("920"):
        return "bj" + code
    if code.startswith(("4", "8", "9")):
        raise DataValidationError(f"Sina fallback was not validated for Beijing Stock Exchange code {code}")
    return ("sh" if code.startswith("6") else "sz") + code


def _fetch_sina_funds(recorder: RequestRecorder, code: str, name: str, as_of: str):
    params = {"page": 1, "num": 30, "sort": "opendate", "asc": 0, "daima": _sina_symbol(code)}
    data = recorder.get_json(f"flow-{code}-sina", SINA_FLOW_URL, params)
    if not isinstance(data, list) or not data:
        raise DataValidationError(f"Sina flow {code}: empty table")
    rows = normalize_sina_funds(data, as_of, code=code, name=name)
    if not rows:
        raise DataValidationError(f"Sina flow {code}: no observations on or before {as_of}")
    return rows


def _fetch_board_members(recorder: RequestRecorder, board: str, as_of: str, popularity: dict[str, int] | None):
    rows: list[dict[str, Any]] = []
    expected_total = None
    page = 1
    page_size = 50
    while expected_total is None or len(rows) < expected_total:
        if page > MAX_MEMBER_PAGES:
            raise DataValidationError(f"{board}: pagination exceeded {MAX_MEMBER_PAGES} pages")
        params = {
            "pn": page,
            "pz": page_size,
            "po": 1,
            "np": 1,
            "fltt": 2,
            "invt": 2,
            "fid": "f3",
            "fs": f"b:{board} f:!50",
            "fields": EASTMONEY_MEMBER_FIELDS,
        }
        payload = _extract_payload(recorder.get_json(f"members-{board}-page{page}", EASTMONEY_MEMBERS_URL, params), f"members {board} page {page}")
        try:
            total = int(payload["total"])
            page_rows = payload["diff"]
        except (KeyError, TypeError, ValueError) as exc:
            raise DataValidationError(f"{board}: invalid pagination payload on page {page}") from exc
        if expected_total is None:
            expected_total = total
        elif total != expected_total:
            raise DataValidationError(f"{board}: provider total changed during pagination")
        if not isinstance(page_rows, list) or not page_rows:
            raise DataValidationError(f"{board}: page {page} is empty before expected total {expected_total}")
        for item in page_rows:
            code = str(item.get("f12", ""))
            if not re.fullmatch(r"\d{6}", code):
                raise DataValidationError(f"{board}: invalid member code {code!r}")
            stamp = item.get("f124")
            as_of_text = None
            if stamp is not None:
                try:
                    as_of_text = dt.datetime.fromtimestamp(float(stamp), SHANGHAI).date().isoformat()
                except (TypeError, ValueError, OSError, OverflowError):
                    as_of_text = None
            row = {
                "board_code": board,
                "code": code,
                "name": item.get("f14"),
                "close": _number(item.get("f2"), field="f2 close"),
                "pct_1d": _number(item.get("f3"), field="f3 pct_1d"),
                "amount_cny": _number(item.get("f6"), field="f6 amount"),
                "main_net_1d_cny": _number(item.get("f62"), field="f62 main_net_1d"),
                "main_ratio_1d_pct": _number(item.get("f184"), field="f184 main_ratio_1d"),
                "pct_5d": _number(item.get("f109"), field="f109 pct_5d"),
                "main_net_5d_cny": _number(item.get("f164"), field="f164 main_net_5d"),
                "main_ratio_5d_pct": _number(item.get("f165"), field="f165 main_ratio_5d"),
                "pct_10d": _number(item.get("f160"), field="f160 pct_10d"),
                "main_net_10d_cny": _number(item.get("f174"), field="f174 main_net_10d"),
                "main_ratio_10d_pct": _number(item.get("f175"), field="f175 main_ratio_10d"),
                "market_cap_cny": _number(item.get("f20"), field="f20 market_cap"),
                "float_market_cap_cny": _number(item.get("f21"), field="f21 float_market_cap"),
                "as_of": as_of_text,
                "source": EASTMONEY_MEMBER_SOURCE,
                "return_field_definition": "f109=5 trading-day return; f160=10 trading-day return",
                "main_flow_field_definition": EASTMONEY_MEMBER_FLOW_DEFINITION,
                "unit": EASTMONEY_MEMBER_UNIT,
            }
            row["popularity_rank_top100"] = (popularity or {}).get(code)
            rows.append(row)
        page += 1
    coverage = validate_member_coverage(expected_total, rows)
    coverage["as_of"] = as_of
    # A short provider response or repeated page cannot be disguised as a full board.
    if not coverage["complete"]:
        raise DataValidationError(f"{board}: incomplete pagination: {coverage}")
    if any(row["as_of"] != as_of for row in rows):
        raise DataValidationError(f"{board}: member snapshot date does not match requested D={as_of}")
    ranking_fields = ("pct_1d", "pct_5d", "amount_cny", "main_net_1d_cny", "main_net_5d_cny")
    missing = [row["code"] for row in rows if any(row.get(key) is None for key in ranking_fields)]
    coverage["ranking_fields_complete"] = not missing
    coverage["missing_ranking_field_codes"] = missing
    if missing:
        raise DataValidationError(f"{board}: missing fields required for leader ranking: {missing[:10]}")
    if popularity is not None:
        for metric, key, reverse in (
            ("pct_1d", "rank_pct_1d", True),
            ("pct_5d", "rank_pct_5d", True),
            ("amount_cny", "rank_amount_cny", True),
            ("main_net_1d_cny", "rank_main_net_1d_cny", True),
            ("main_net_5d_cny", "rank_main_net_5d_cny", True),
        ):
            ordered = sorted(rows, key=lambda row: float(row[metric]), reverse=reverse)
            for rank, row in enumerate(ordered, 1):
                row[key] = rank
        for row in rows:
            row["rank_popularity_rank_top100"] = None
        for rank, row in enumerate(sorted((row for row in rows if row.get("popularity_rank_top100") is not None), key=lambda x: x["popularity_rank_top100"]), 1):
            row["rank_popularity_rank_top100"] = rank
    return rows, coverage


def _validate_popularity_metadata(metadata: Any, as_of: str) -> dict[str, Any]:
    if not isinstance(metadata, dict):
        raise DataValidationError("popularity snapshot requires metadata")
    try:
        metadata_date = _normalize_market_date(metadata.get("as_of"), field="popularity as_of")
    except DataValidationError as exc:
        raise DataValidationError("popularity metadata requires an ISO as_of date") from exc
    source = metadata.get("source")
    if source not in (EASTMONEY_POPULARITY_SOURCE, EASTMONEY_POPULARITY_URL):
        raise DataValidationError("popularity metadata source must identify the Eastmoney top-100 endpoint")
    if metadata_date != as_of:
        raise DataValidationError(f"popularity snapshot date {metadata_date} does not match requested D={as_of}")
    if metadata.get("complete") is not True or metadata.get("expected_count") != 100:
        raise DataValidationError("popularity metadata must declare a complete 100-row top-100 snapshot")
    if (
        metadata.get("unique_codes") != 100
        or metadata.get("received_count") != 100
        or metadata.get("rank_min") != 1
        or metadata.get("rank_max") != 100
        or metadata.get("top100_truncated") is not True
    ):
        raise DataValidationError("popularity metadata must certify 100 unique rows with continuous ranks 1..100")
    return {**metadata, "as_of": metadata_date, "source": source}


def _parse_popularity_snapshot(
    raw: Any, *, as_of: str, online: bool
) -> tuple[dict[str, int], dict[str, Any]]:
    if online:
        today = dt.datetime.now(SHANGHAI).date().isoformat()
        if as_of != today:
            raise DataValidationError(
                f"live popularity is current-day only (today={today}, requested D={as_of}); provide a dated archive"
            )
        values = raw.get("data") if isinstance(raw, dict) else raw
        metadata = {
            "as_of": as_of,
            "source": EASTMONEY_POPULARITY_SOURCE,
            "complete": True,
            "expected_count": 100,
        }
    else:
        if not isinstance(raw, dict) or not isinstance(raw.get("data"), list):
            raise DataValidationError("saved popularity JSON must contain metadata and a data list")
        values = raw["data"]
        metadata = _validate_popularity_metadata(raw.get("metadata"), as_of)
    if not isinstance(values, list) or len(values) != 100:
        raise DataValidationError("popularity endpoint must return exactly 100 rows")
    ranks_by_code: dict[str, int] = {}
    codes_by_rank: dict[int, str] = {}
    for item in values:
        if not isinstance(item, dict) or item.get("rk") is None or item.get("sc") is None:
            raise DataValidationError("popularity rows require symbol sc and rank rk")
        symbol = str(item["sc"]).upper()
        code = symbol[2:] if len(symbol) == 8 and symbol[:2] in ("SH", "SZ", "BJ") else symbol
        if not re.fullmatch(r"\d{6}", code):
            raise DataValidationError(f"invalid popularity stock symbol: {symbol!r}")
        rank_value = _number(item["rk"], field=f"popularity rank for {code}")
        if rank_value is None or not float(rank_value).is_integer():
            raise DataValidationError(f"popularity rank for {code} must be an integer")
        rank = int(rank_value)
        if not 1 <= rank <= 100:
            raise DataValidationError(f"popularity rank for {code} must be between 1 and 100")
        if code in ranks_by_code or rank in codes_by_rank:
            raise DataValidationError("popularity snapshot contains duplicate stock codes or ranks")
        ranks_by_code[code] = rank
        codes_by_rank[rank] = code
    if set(codes_by_rank) != set(range(1, 101)):
        raise DataValidationError("popularity snapshot ranks must be a continuous 1..100 sequence")
    normalized_metadata = {
        **metadata,
        "unique_codes": len(ranks_by_code),
        "received_count": len(values),
        "rank_min": min(codes_by_rank),
        "rank_max": max(codes_by_rank),
        "top100_truncated": True,
    }
    return ranks_by_code, normalized_metadata


def _load_popularity(
    path: str | None, recorder: RequestRecorder, *, as_of: str
) -> tuple[dict[str, int], dict[str, Any]]:
    if path:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    else:
        today = dt.datetime.now(SHANGHAI).date().isoformat()
        if as_of != today:
            raise DataValidationError(
                f"live popularity is current-day only (today={today}, requested D={as_of}); provide a dated archive"
            )
        raw = recorder.post_json(
            "popularity-top100",
            EASTMONEY_POPULARITY_URL,
            {"appId": "appId01", "globalId": "786e4c21-70dc-435a-93bb-38", "marketType": "", "pageNo": 1, "pageSize": 100},
        )
    return _parse_popularity_snapshot(raw, as_of=as_of, online=path is None)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fields = list(dict.fromkeys(key for row in rows for key in row.keys()))
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _rank_path_conflicts(args: argparse.Namespace) -> list[str]:
    output_dir = Path(args.out).expanduser().resolve()
    inputs = [Path(args.members_json).expanduser().resolve()]
    if args.validation_json:
        inputs.append(Path(args.validation_json).expanduser().resolve())
    if args.popularity_json:
        inputs.append(Path(args.popularity_json).expanduser().resolve())
    outputs = [
        (output_dir / "leaders.json").resolve(),
        (output_dir / "validation.json").resolve(),
    ]
    output_set = set(outputs)
    conflicts = []
    for input_path in inputs:
        if input_path in output_set:
            conflicts.append(str(input_path))
            continue
        for output_path in outputs:
            try:
                same_file = input_path.exists() and output_path.exists() and input_path.samefile(output_path)
            except OSError:
                same_file = False
            if same_file:
                conflicts.append(str(input_path))
                break
    return conflicts


def _validate_member_popularity_intersection(rows: list[dict[str, Any]]) -> None:
    code_to_rank: dict[str, int] = {}
    rank_to_code: dict[int, str] = {}
    for row in rows:
        raw_rank = row.get("popularity_rank_top100")
        if raw_rank is None:
            continue
        rank_value = _number(raw_rank, field="popularity_rank_top100")
        if rank_value is None or not float(rank_value).is_integer() or not 1 <= rank_value <= 100:
            raise DataValidationError("member popularity ranks must be integers from 1 through 100")
        rank = int(rank_value)
        code = str(row.get("code", "")).zfill(6)
        if code in code_to_rank and code_to_rank[code] != rank:
            raise DataValidationError(f"popularity rank conflicts for member {code}")
        if rank in rank_to_code and rank_to_code[rank] != code:
            raise DataValidationError(f"popularity rank {rank} is assigned to multiple member codes")
        code_to_rank[code] = rank
        rank_to_code[rank] = code


def _validate_member_flow_contract(rows: list[dict[str, Any]]) -> None:
    for row in rows:
        if row.get("source") != EASTMONEY_MEMBER_SOURCE:
            raise DataValidationError(f"member {row.get('code')} source must be {EASTMONEY_MEMBER_SOURCE}")
        if row.get("main_flow_field_definition") != EASTMONEY_MEMBER_FLOW_DEFINITION:
            raise DataValidationError(f"member {row.get('code')} has an unsupported main-flow definition")
        if row.get("unit") != EASTMONEY_MEMBER_UNIT:
            raise DataValidationError(f"member {row.get('code')} unit must be {EASTMONEY_MEMBER_UNIT}")


def _flow_window_complete(rows: list[dict[str, Any]], as_of: str, trade_dates: list[str] | None) -> tuple[bool, dict[str, Any]]:
    summary = summarize_daily_rows(rows, as_of, trade_dates)
    complete = bool(
        summary["today_present"]
        and summary["window_5d_complete"]
        and summary["window_10d_complete"]
        and summary["as_of_is_trading_day"]
    )
    return complete, summary


def run_fetch(args: argparse.Namespace, *, transport: HttpTransport | None = None) -> int:
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    validation: dict[str, Any] = {
        "date": args.date,
        "fetched_at": _now_iso(),
        "timezone": "Asia/Shanghai",
        "http_success": False,
        "business_complete": False,
        "overall_pass": False,
        "stock_funds": {},
        "boards": {},
        "requests": [],
    }
    recorder = RequestRecorder(
        out_dir,
        transport or UrlLibTransport(),
        endpoint_base_url=args.endpoint_base_url,
        as_of=args.date,
    )
    fatal_errors = []
    try:
        _parse_day(args.date)
        stocks = []
        for code in args.stocks or []:
            if code not in stocks:
                stocks.append(code)
        boards = []
        for code in args.boards or []:
            if code not in boards:
                boards.append(code)
        if not stocks and not boards:
            raise DataValidationError("at least one --stocks code or --boards code is required")
        if any(not re.fullmatch(r"\d{6}", code) for code in stocks):
            raise DataValidationError("every --stocks value must be a six-digit code")
        if any(not re.fullmatch(r"BK\d{4}", code) for code in boards):
            raise DataValidationError("every --boards value must be a board code such as BK1037")
        trade_dates = load_trade_dates(args.calendar_json)
        if args.calendar_json and args.date not in (trade_dates or []):
            raise DataValidationError(f"requested D={args.date} is missing from the supplied trading calendar")
        validation["calendar"] = {
            "path": args.calendar_json,
            "available": trade_dates is not None,
            "date_count": len(trade_dates or []),
            "contains_requested_date": args.date in (trade_dates or []),
        }
        popularity = None
        popularity_status = "not_requested"
        popularity_metadata = None
        if boards:
            try:
                popularity, popularity_metadata = _load_popularity(
                    args.popularity_json, recorder, as_of=args.date
                )
                popularity_status = popularity_metadata["source"]
            except Exception as exc:
                popularity_status = f"failed: {type(exc).__name__}: {exc}"
                fatal_errors.append(f"popularity: {popularity_status}")
        validation["popularity_source"] = popularity_status
        validation["popularity_metadata"] = popularity_metadata

        normalized_funds: list[dict[str, Any]] = []
        for code in stocks:
            name = code
            provider_attempts = []
            providers = [args.flow_provider] if args.flow_provider != "auto" else ["eastmoney", "sina"]
            successful_series = []
            errors = []
            for provider in providers:
                try:
                    if provider == "eastmoney":
                        candidate = _fetch_eastmoney_funds(recorder, code, name, "stock", args.date)
                    else:
                        candidate = _fetch_sina_funds(recorder, code, name, args.date)
                    complete, candidate_summary = _flow_window_complete(candidate, args.date, trade_dates)
                    successful_series.append((provider, candidate, complete, candidate_summary))
                    provider_attempts.append({
                        "provider": provider,
                        "status": "complete" if complete else "partial",
                        "row_count": len(candidate),
                        "coverage": candidate_summary,
                    })
                    if complete:
                        break
                except Exception as exc:
                    errors.append(f"{provider}: {type(exc).__name__}: {exc}")
                    provider_attempts.append({"provider": provider, "status": "failed", "error": errors[-1]})
            if not successful_series:
                validation["stock_funds"][code] = {"http_success": False, "business_complete": False, "errors": errors}
                fatal_errors.append(f"stock {code}: all configured providers failed")
                continue
            chosen_provider, rows, complete, summary = next(
                (result for result in successful_series if result[2]),
                max(successful_series, key=lambda result: len(result[1])),
            )
            # Eastmoney names are returned by the endpoint; Sina intentionally does not
            # provide the name in this API response, so use the six-digit code if unknown.
            for row in rows:
                if row.get("name") and row["name"] != code:
                    name = row["name"]
                row["name"] = name
            normalized_funds.extend(rows)
            fund_meta = {
                "provider": "东方财富" if chosen_provider == "eastmoney" else "新浪",
                "provider_code": chosen_provider,
                "flow_definition": rows[-1]["flow_definition"],
                "http_success": True,
                "business_complete": complete,
                "provider_attempts": provider_attempts,
                "row_count": len(rows),
                **summary,
            }
            validation["stock_funds"][code] = fund_meta
            if not complete:
                fatal_errors.append(f"stock {code}: missing D/5d/10d trading-session coverage")

        board_fund_rows = []
        members_all = []
        leaders_all = []
        for board in boards:
            board_info: dict[str, Any] = {
                "http_success": False,
                "business_complete": False,
                "board_history_complete": False,
                "board_fixed_basket_complete": False,
            }
            flow_rows = []
            flow_summary = None
            flow_error = None
            try:
                flow_rows = _fetch_eastmoney_funds(recorder, board, board, "board", args.date)
                board_fund_rows.extend(flow_rows)
                flow_complete, flow_summary = _flow_window_complete(flow_rows, args.date, trade_dates)
                board_info["board_history_complete"] = flow_complete
                board_info["http_success"] = True
            except Exception as exc:
                flow_error = f"{type(exc).__name__}: {exc}"
                board_info["board_history_error"] = flow_error
                validation.setdefault("limitations", []).append(
                    f"{board}: official daily board flow history unavailable; fixed-D member basket will be used if complete"
                )
            try:
                board_members, coverage = _fetch_board_members(recorder, board, args.date, popularity)
                coverage["popularity_available"] = popularity is not None
                coverage["popularity_top100_intersection_count"] = sum(row["popularity_rank_top100"] is not None for row in board_members)
                leaders = select_board_leaders(board_members, board_complete=coverage["complete"] and coverage.get("ranking_fields_complete", True), popularity_available=popularity is not None)
                basket = aggregate_fixed_member_basket(board_members, coverage.get("expected_total"))
                members_all.extend(board_members)
                leaders_all.append({"board_code": board, **leaders})
                board_info["board_fixed_basket_complete"] = basket["complete"]
                board_requests = [
                    request for request in recorder.requests
                    if request.get("request_name", "").startswith(f"flow-{board}")
                    or request.get("request_name", "").startswith(f"members-{board}-")
                ]
                board_info = {
                    **board_info,
                    "http_success": bool(board_requests) and all(request.get("status") == "ok" for request in board_requests),
                    "flow_provider": "东方财富",
                    "flow_definition": flow_rows[-1]["flow_definition"] if flow_rows else None,
                    "flow_business_complete": board_info["board_history_complete"],
                    "official_board_history": flow_summary,
                    "fixed_member_basket": basket,
                    "business_complete": bool(coverage["complete"] and coverage.get("ranking_fields_complete") and basket["complete"] and leaders["roles_complete"]),
                    "coverage": coverage,
                    "leader_selection": leaders,
                }
                if not board_info["business_complete"]:
                    fatal_errors.append(f"board {board}: membership, fixed-D basket, or leader roles incomplete")
            except Exception as exc:
                board_info["error"] = f"{type(exc).__name__}: {exc}"
                fatal_errors.append(f"board {board}: {board_info['error']}")
            validation["boards"][board] = board_info

        _write_json(out_dir / "normalized" / "stock-funds.json", normalized_funds)
        _write_csv(out_dir / "normalized" / "stock-funds.csv", normalized_funds)
        _write_json(out_dir / "normalized" / "board-funds.json", board_fund_rows)
        _write_csv(out_dir / "normalized" / "board-funds.csv", board_fund_rows)
        _write_json(out_dir / "normalized" / "board-members.json", members_all)
        _write_csv(out_dir / "normalized" / "board-members.csv", members_all)
        _write_json(out_dir / "normalized" / "leaders.json", leaders_all)
        validation["http_success"] = all(request.get("status") == "ok" for request in recorder.requests)
        validation["business_complete"] = not fatal_errors and all(
            item.get("business_complete") for item in validation["stock_funds"].values()
        ) and all(item.get("business_complete") for item in validation["boards"].values()) and (popularity is not None if boards else True)
        validation["overall_pass"] = validation["business_complete"]
        validation["errors"] = fatal_errors
    except Exception as exc:
        fatal_errors.append(f"{type(exc).__name__}: {exc}")
        validation["errors"] = fatal_errors
    finally:
        validation["requests"] = recorder.requests
        validation["request_count"] = len(recorder.requests)
        validation["http_attempts_with_errors"] = sum(request.get("status") != "ok" for request in recorder.requests)
        _write_json(out_dir / "validation.json", validation)
    return 0 if validation.get("overall_pass") else 1


def run_rank(args: argparse.Namespace, *, transport: HttpTransport | None = None) -> int:
    """Re-rank saved standardized member rows without contacting data providers."""
    del transport
    conflicts = _rank_path_conflicts(args)
    if conflicts:
        print(
            "rank output would overwrite an input file: " + ", ".join(conflicts),
            file=sys.stderr,
        )
        return 2
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    validation = {
        "date": args.date,
        "fetched_at": _now_iso(),
        "timezone": "Asia/Shanghai",
        "http_success": None,
        "business_complete": False,
        "overall_pass": False,
        "mode": "read_only_rank",
        "members_source": str(Path(args.members_json)),
        "boards": {},
    }
    errors = []
    try:
        _parse_day(args.date)
        raw_members = json.loads(Path(args.members_json).read_text(encoding="utf-8"))
        if isinstance(raw_members, dict):
            groups = raw_members.get("boards")
            if not isinstance(groups, list):
                raise DataValidationError("members JSON object must contain a boards array")
            members = [row for group in groups for row in group.get("members", [])]
        elif isinstance(raw_members, list):
            members = raw_members
        else:
            raise DataValidationError("members JSON must be a list or an object containing boards")
        raw_validation = json.loads(Path(args.validation_json).read_text(encoding="utf-8")) if args.validation_json else {}
        validation_date = _normalize_market_date(raw_validation.get("date"), field="source validation date")
        if validation_date != args.date:
            raise DataValidationError(
                f"source validation date {validation_date} does not match requested D={args.date}"
            )
        popularity_metadata = None
        if args.popularity_json:
            raw_popularity = json.loads(Path(args.popularity_json).read_text(encoding="utf-8"))
            rank_map, popularity_metadata = _parse_popularity_snapshot(
                raw_popularity, as_of=args.date, online=False
            )
            for row in members:
                row["popularity_rank_top100"] = rank_map.get(str(row.get("code", "")).zfill(6))
        elif raw_validation.get("popularity_metadata") is not None:
            popularity_metadata = _validate_popularity_metadata(
                raw_validation["popularity_metadata"], args.date
            )
        _validate_member_popularity_intersection(members)
        _validate_member_flow_contract(members)
        validation["popularity_metadata"] = popularity_metadata
        groups: dict[str, list[dict[str, Any]]] = {}
        for row in members:
            board = str(row.get("board_code", ""))
            if not re.fullmatch(r"BK\d{4}", board):
                raise DataValidationError(f"invalid or missing board_code in member input: {board!r}")
            row_date = _normalize_market_date(row.get("as_of"), field=f"member {row.get('code')} as_of")
            if row_date != args.date:
                raise DataValidationError(f"member {row.get('code')} does not match requested D={args.date}")
            row["as_of"] = row_date
            groups.setdefault(board, []).append(row)
        if not groups:
            raise DataValidationError("no board members found")
        leaders_all = []
        for board, rows in sorted(groups.items()):
            old_board = raw_validation.get("boards", {}).get(board, {})
            old_coverage = old_board.get("coverage", {})
            coverage_date = _normalize_market_date(old_coverage.get("as_of"), field=f"{board} coverage as_of")
            if coverage_date != args.date:
                raise DataValidationError(
                    f"{board} coverage date {coverage_date} does not match requested D={args.date}"
                )
            expected = old_coverage.get("expected_total")
            coverage = validate_member_coverage(expected, rows)
            fields = ("pct_1d", "pct_5d", "amount_cny", "main_net_1d_cny", "main_net_5d_cny")
            coverage["ranking_fields_complete"] = all(
                all(_number(row.get(field), field=field) is not None for field in fields)
                for row in rows
            )
            coverage["as_of"] = args.date
            coverage["popularity_available"] = popularity_metadata is not None
            complete = coverage["complete"] and coverage["ranking_fields_complete"] and old_coverage.get("complete") is True
            result = select_board_leaders(rows, board_complete=complete, popularity_available=coverage["popularity_available"])
            basket = aggregate_fixed_member_basket(rows, expected)
            leaders_all.append({"board_code": board, **result, "fixed_member_basket": basket})
            validation["boards"][board] = {
                "business_complete": bool(complete and basket["complete"] and result["roles_complete"]),
                "coverage": coverage,
                "fixed_member_basket": basket,
                "leader_selection": result,
            }
            if not validation["boards"][board]["business_complete"]:
                errors.append(f"{board}: expected full coverage evidence and ranking fields are required")
        _write_json(out_dir / "leaders.json", leaders_all)
        validation["business_complete"] = not errors and all(item["business_complete"] for item in validation["boards"].values())
        validation["overall_pass"] = validation["business_complete"]
        validation["errors"] = errors
    except Exception as exc:
        validation["errors"] = [f"{type(exc).__name__}: {exc}"]
    _write_json(out_dir / "validation.json", validation)
    return 0 if validation["overall_pass"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Fetch and validate A-share review data")
    subparsers = parser.add_subparsers(dest="command", required=True)
    fetch = subparsers.add_parser("fetch", help="fetch daily flow history and full board members")
    fetch.add_argument("--date", required=True, help="requested trading date (YYYY-MM-DD)")
    fetch.add_argument("--out", required=True, help="output directory for raw and normalized data")
    fetch.add_argument("--stocks", nargs="*", default=[], help="six-digit stock codes")
    fetch.add_argument("--boards", nargs="*", default=[], help="board codes such as BK1037")
    fetch.add_argument("--popularity-json", help="optional saved Eastmoney popularity top-100 response")
    fetch.add_argument("--calendar-json", help="trading calendar JSON; required for complete 5/10-session status")
    fetch.add_argument("--flow-provider", choices=("auto", "eastmoney", "sina"), default="auto", help="auto uses complete Eastmoney stock history first and falls back to a complete Sina series")
    fetch.add_argument("--endpoint-base-url", help=argparse.SUPPRESS)
    fetch.set_defaults(handler=run_fetch)
    rank = subparsers.add_parser("rank", help="replay leader ranking from saved member JSON without network access")
    rank.add_argument("--date", required=True, help="member snapshot date (YYYY-MM-DD)")
    rank.add_argument("--members-json", required=True, help="standardized member array from normalized/board-members.json")
    rank.add_argument("--validation-json", required=True, help="validation.json from the corresponding fetch run")
    rank.add_argument("--out", required=True, help="output directory for replayed leaders and validation")
    rank.add_argument("--popularity-json", help="optional saved Eastmoney popularity top-100 response")
    rank.set_defaults(handler=run_rank)
    return parser


def main(argv: list[str] | None = None, *, transport: HttpTransport | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.handler(args, transport=transport)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
