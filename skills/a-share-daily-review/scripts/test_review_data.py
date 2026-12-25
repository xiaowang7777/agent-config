import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from review_data import (
    DataValidationError,
    RequestRecorder,
    _fetch_sina_funds,
    _load_popularity,
    _sina_symbol,
    aggregate_fixed_member_basket,
    decode_change_type,
    load_trade_dates,
    main,
    normalize_fund_klines,
    normalize_sina_funds,
    select_board_leaders,
    summarize_daily_rows,
    validate_member_coverage,
)


def make_kline(day, main, large=None, super_flow=None, close=10, pct=1):
    large = main if large is None else large
    super_flow = 0 if super_flow is None else super_flow
    # Eastmoney f51..f65: date, main, small, medium, large, super, ratios..., price.
    fields = [day, main, 0, 0, large, super_flow, 0, 0, 0, 0, 0, close, pct, 0, 0]
    return ",".join(map(str, fields))


def popularity_snapshot(as_of):
    return {
        "metadata": {
            "as_of": as_of,
            "source": "东方财富人气榜前100",
            "complete": True,
            "expected_count": 100,
            "unique_codes": 100,
            "received_count": 100,
            "rank_min": 1,
            "rank_max": 100,
            "top100_truncated": True,
        },
        "data": [{"sc": f"SH{rank:06d}", "rk": rank} for rank in range(1, 101)],
    }


def normalized_rank_members(as_of="2026-10-19T16:00:00.000Z"):
    return [
        {
            "board_code": "BK0001", "code": "000001", "name": "000001",
            "as_of": as_of, "source": "东方财富", "unit": "CNY yuan",
            "main_flow_field_definition": "f62=1d, f164=5d, f174=10d main flow, CNY yuan",
            "pct_1d": 1, "pct_5d": 20, "amount_cny": 1000,
            "main_net_1d_cny": 2, "main_net_5d_cny": 10,
            "main_net_10d_cny": 20, "popularity_rank_top100": 1,
        },
        {
            "board_code": "BK0001", "code": "000002", "name": "000002",
            "as_of": as_of, "source": "东方财富", "unit": "CNY yuan",
            "main_flow_field_definition": "f62=1d, f164=5d, f174=10d main flow, CNY yuan",
            "pct_1d": 1, "pct_5d": 15, "amount_cny": 1000,
            "main_net_1d_cny": 20, "main_net_5d_cny": 100,
            "main_net_10d_cny": 200, "popularity_rank_top100": None,
        },
        {
            "board_code": "BK0001", "code": "000003", "name": "000003",
            "as_of": as_of, "source": "东方财富", "unit": "CNY yuan",
            "main_flow_field_definition": "f62=1d, f164=5d, f174=10d main flow, CNY yuan",
            "pct_1d": 1, "pct_5d": 5, "amount_cny": 1000,
            "main_net_1d_cny": 1, "main_net_5d_cny": 2,
            "main_net_10d_cny": 4, "popularity_rank_top100": None,
        },
    ]


def rank_source_validation(as_of="2026-10-20"):
    return {
        "date": as_of,
        "popularity_source": "东方财富人气榜前100",
        "popularity_metadata": {
            "as_of": "2026-10-20", "source": "东方财富人气榜前100",
            "complete": True, "expected_count": 100, "unique_codes": 100,
            "received_count": 100, "rank_min": 1, "rank_max": 100,
            "top100_truncated": True,
        },
        "boards": {"BK0001": {"coverage": {
            "as_of": "2026-10-20", "expected_total": 3, "complete": True,
        }}},
    }


class PureLogicTests(unittest.TestCase):
    def setUp(self):
        self.sessions = [
            (date(2026, 1, 5) + timedelta(days=i)).isoformat()
            for i in range(10)
        ]

    def test_event_direction_uses_type_code_and_ignores_m(self):
        self.assertEqual(decode_change_type({"t": 8194, "m": 1}), "大笔卖出")
        self.assertEqual(decode_change_type({"t": 8193, "m": 0}), "大笔买入")

    def test_daily_summary_sums_daily_flows_not_a_cumulative_field(self):
        rows = [
            {"date": day, "main_net_yuan": float(i * 10), "close": 10.0, "change_pct": 0.0}
            for i, day in enumerate(self.sessions, 1)
        ]
        result = summarize_daily_rows(rows, self.sessions[-1], self.sessions)
        self.assertEqual(result["main_net_today_yuan"], 100.0)
        self.assertEqual(result["main_net_5d_yuan"], 400.0)
        self.assertEqual(result["main_net_10d_yuan"], 550.0)
        self.assertEqual(result["positive_days_5d"], 5)

    def test_daily_rows_are_derived_from_large_plus_super_flow(self):
        normalized = normalize_fund_klines(
            [make_kline(self.sessions[-1], 30, large=20, super_flow=10)],
            "2026-01-14",
            code="000001",
            name="测试股",
            kind="stock",
        )
        self.assertEqual(normalized[0]["main_net_yuan"], 30.0)
        with self.assertRaises(DataValidationError):
            normalize_fund_klines(
                [make_kline(self.sessions[-1], 50, large=20, super_flow=10)],
                "2026-01-14",
                code="000001",
                name="测试股",
                kind="stock",
            )

    def test_missing_session_and_new_listing_do_not_get_filled_with_zero(self):
        rows = [
            {"date": day, "main_net_yuan": 5.0, "close": 10.0, "change_pct": 1.0}
            for day in self.sessions[-5:]
            if day != self.sessions[-3]
        ]
        result = summarize_daily_rows(rows, self.sessions[-1], self.sessions)
        self.assertFalse(result["window_5d_complete"])
        self.assertIsNone(result["main_net_5d_yuan"])
        self.assertIsNone(result["main_net_10d_yuan"])

        new_listing = rows[-2:]
        result = summarize_daily_rows(new_listing, self.sessions[-1], self.sessions)
        self.assertFalse(result["window_5d_complete"])
        self.assertEqual(result["available_days_5d"], 2)
        self.assertIsNone(result["main_net_5d_yuan"])

    def test_conflicting_duplicate_dates_are_rejected(self):
        rows = [
            {"date": self.sessions[-1], "main_net_yuan": 5.0, "close": 10.0, "change_pct": 1.0},
            {"date": self.sessions[-1], "main_net_yuan": 6.0, "close": 10.0, "change_pct": 1.0},
        ]
        with self.assertRaises(DataValidationError):
            summarize_daily_rows(rows, self.sessions[-1], self.sessions)

    def test_unsorted_source_dates_are_rejected_before_aggregation(self):
        klines = [
            make_kline(self.sessions[-1], 10),
            make_kline(self.sessions[-3], 20),
            make_kline(self.sessions[-2], 30),
        ]
        with self.assertRaises(DataValidationError):
            normalize_fund_klines(
                klines, self.sessions[-1], code="000001", name="测试股", kind="stock"
            )

    def test_daily_aggregator_rejects_non_daily_or_ambiguous_source_fields(self):
        rows = [{"date": self.sessions[-1], "main_net_5d_cny": 500.0}]
        with self.assertRaises(DataValidationError):
            summarize_daily_rows(rows, self.sessions[-1], self.sessions)

    def test_sina_fallback_keeps_its_own_flow_definition_and_percent_units(self):
        sample = [{
            "opendate": self.sessions[-1], "trade": "24.6700", "changeratio": "0.199903",
            "r0_net": "941133257.8000", "r0_ratio": "0.43107405",
        }]
        row = normalize_sina_funds(sample, self.sessions[-1], code="300115", name="长盈精密")[0]
        self.assertEqual(row["source"], "新浪")
        self.assertAlmostEqual(row["main_net_yuan"], 941133257.8)
        self.assertAlmostEqual(row["change_pct"], 19.9903)
        self.assertAlmostEqual(row["main_net_pct"], 43.107405)
        with self.assertRaises(DataValidationError):
            summarize_daily_rows(
                [row, {**row, "date": self.sessions[-2], "source": "东方财富"}],
                self.sessions[-1],
                self.sessions,
            )

    def test_calendar_loader_accepts_trade_date_and_iso_timestamp(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "calendar.json"
            path.write_text(json.dumps([
                {"trade_date": "2026-10-20T00:00:00.000"},
                {"trade_date": "2026-10-19T00:00:00.000+08:00"},
            ]))
            self.assertEqual(load_trade_dates(str(path)), ["2026-10-19", "2026-10-20"])

    def test_calendar_loader_rejects_empty_or_unrecognized_rows(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "calendar.json"
            for payload in ([], [{"trade_date": None}], {"data": []}):
                path.write_text(json.dumps(payload))
                with self.subTest(payload=payload), self.assertRaises(DataValidationError):
                    load_trade_dates(str(path))

    def test_sina_symbol_maps_verified_beijing_920_code(self):
        self.assertEqual(_sina_symbol("920096"), "bj920096")
        with self.assertRaises(DataValidationError):
            _sina_symbol("430047")

    def test_saved_popularity_requires_current_complete_unique_top100_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            raw_path = root / "popularity.json"
            recorder = RequestRecorder(root / "out", _FixtureTransport(), as_of="2026-10-20")
            incomplete = popularity_snapshot("2026-10-20")
            incomplete["data"] = incomplete["data"][:1]
            raw_path.write_text(json.dumps(incomplete))
            with self.assertRaises(DataValidationError):
                _load_popularity(str(raw_path), recorder, as_of="2026-10-20")

            complete = popularity_snapshot("2026-10-20")
            raw_path.write_text(json.dumps(complete))
            rank_map, metadata = _load_popularity(str(raw_path), recorder, as_of="2026-10-20")
            self.assertEqual(len(rank_map), 100)
            self.assertEqual(metadata["as_of"], "2026-10-20")
            self.assertTrue(metadata["complete"])

            incomplete_metadata = popularity_snapshot("2026-10-20")
            incomplete_metadata["metadata"]["received_count"] = 99
            raw_path.write_text(json.dumps(incomplete_metadata))
            with self.assertRaises(DataValidationError):
                _load_popularity(str(raw_path), recorder, as_of="2026-10-20")

            duplicate = popularity_snapshot("2026-10-20")
            duplicate["data"][1]["sc"] = duplicate["data"][0]["sc"]
            raw_path.write_text(json.dumps(duplicate))
            with self.assertRaises(DataValidationError):
                _load_popularity(str(raw_path), recorder, as_of="2026-10-20")

            duplicate_rank = popularity_snapshot("2026-10-20")
            duplicate_rank["data"][1]["rk"] = duplicate_rank["data"][0]["rk"]
            raw_path.write_text(json.dumps(duplicate_rank))
            with self.assertRaises(DataValidationError):
                _load_popularity(str(raw_path), recorder, as_of="2026-10-20")

            rank_gap = popularity_snapshot("2026-10-20")
            rank_gap["data"][1]["rk"] = 3
            raw_path.write_text(json.dumps(rank_gap))
            with self.assertRaises(DataValidationError):
                _load_popularity(str(raw_path), recorder, as_of="2026-10-20")

            fractional_rank = popularity_snapshot("2026-10-20")
            fractional_rank["data"][1]["rk"] = 2.1
            raw_path.write_text(json.dumps(fractional_rank))
            with self.assertRaises(DataValidationError):
                _load_popularity(str(raw_path), recorder, as_of="2026-10-20")

            stale = popularity_snapshot("2026-10-19")
            raw_path.write_text(json.dumps(stale))
            with self.assertRaises(DataValidationError):
                _load_popularity(str(raw_path), recorder, as_of="2026-10-20")

    def test_online_popularity_is_not_requested_for_historical_date(self):
        with tempfile.TemporaryDirectory() as temp:
            transport = _FixtureTransport()
            recorder = RequestRecorder(Path(temp) / "out", transport, as_of="1900-01-01")
            with self.assertRaises(DataValidationError):
                _load_popularity(None, recorder, as_of="1900-01-01")
            self.assertEqual(transport.request_log, [])

    def test_online_popularity_accepts_only_complete_current_day_top100(self):
        today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
        with tempfile.TemporaryDirectory() as temp:
            transport = _FixtureTransport()
            recorder = RequestRecorder(Path(temp) / "out", transport, as_of=today)
            ranks, metadata = _load_popularity(None, recorder, as_of=today)
            self.assertEqual(len(ranks), 100)
            self.assertTrue(metadata["complete"])
            self.assertEqual(metadata["as_of"], today)

    def test_sina_fetch_requests_beijing_prefix_for_920096(self):
        with tempfile.TemporaryDirectory() as temp:
            transport = _FixtureTransport(mode="eastmoney_fail_sina_success")
            recorder = RequestRecorder(Path(temp) / "out", transport, as_of="2026-10-20")
            rows = _fetch_sina_funds(recorder, "920096", "测试北交所股票", "2026-10-20")
            self.assertEqual(len(rows), len(_FixtureTransport.session_dates))
            self.assertEqual(transport.request_log[0]["params"]["daima"], "bj920096")

    def test_missing_page_or_duplicate_codes_never_pass_complete_coverage(self):
        rows = [{"code": "000001"}, {"code": "000002"}]
        self.assertFalse(validate_member_coverage(3, rows)["complete"])
        duplicated = [{"code": "000001"}, {"code": "000001"}, {"code": "000003"}]
        self.assertFalse(validate_member_coverage(3, duplicated)["complete"])
        complete = [{"code": "000001"}, {"code": "000002"}, {"code": "000003"}]
        self.assertTrue(validate_member_coverage(3, complete)["complete"])

    def test_hot_leader_can_have_negative_flow_and_roles_deduplicate_to_three(self):
        rows = [
            {"code": "000001", "name": "人气股", "popularity_rank_top100": 4,
             "pct_5d": 5, "pct_1d": 2, "amount_cny": 100, "main_net_1d_cny": -1,
             "main_net_5d_cny": -1},
            {"code": "000002", "name": "领涨股", "popularity_rank_top100": None,
             "pct_5d": 18, "pct_1d": 3, "amount_cny": 100, "main_net_1d_cny": 5,
             "main_net_5d_cny": 5},
            {"code": "000003", "name": "资金股", "popularity_rank_top100": None,
             "pct_5d": 1, "pct_1d": 0, "amount_cny": 100, "main_net_1d_cny": 10,
             "main_net_5d_cny": 10},
            {"code": "000004", "name": "顺延股", "popularity_rank_top100": None,
             "pct_5d": 17, "pct_1d": 1, "amount_cny": 100, "main_net_1d_cny": 1,
             "main_net_5d_cny": 1},
        ]
        leaders = select_board_leaders(rows, board_complete=True, popularity_available=True)
        self.assertLessEqual(len(leaders["leaders"]), 3)
        by_code = {row["code"]: row for row in leaders["leaders"]}
        self.assertIn("人气龙头", by_code["000001"]["roles"])
        self.assertEqual(by_code["000001"]["main_net_5d_cny"], -1)
        self.assertIn("领涨龙头", by_code["000002"]["roles"])
        self.assertTrue(leaders["roles_complete"])

    def test_overlapping_popularity_and_leading_roles_merge_and_continue(self):
        rows = [
            {"code": "000001", "name": "双料股", "popularity_rank_top100": 1,
             "pct_5d": 20, "pct_1d": 9, "amount_cny": 100, "main_net_1d_cny": 10,
             "main_net_5d_cny": 15},
            {"code": "000002", "name": "顺延股", "popularity_rank_top100": None,
             "pct_5d": 18, "pct_1d": 8, "amount_cny": 90, "main_net_1d_cny": 9,
             "main_net_5d_cny": 12},
            {"code": "000003", "name": "资金股", "popularity_rank_top100": None,
             "pct_5d": 5, "pct_1d": 2, "amount_cny": 80, "main_net_1d_cny": 50,
             "main_net_5d_cny": 100},
        ]
        leaders = select_board_leaders(rows, board_complete=True, popularity_available=True)
        self.assertLessEqual(len(leaders["leaders"]), 3)
        self.assertEqual(len({row["code"] for row in leaders["leaders"]}), len(leaders["leaders"]))
        self.assertIn("人气龙头", leaders["leaders"][0]["roles"])
        self.assertIn("领涨龙头", leaders["leaders"][0]["roles"])
        self.assertIn("领涨顺延", leaders["leaders"][1]["roles"])

    def test_fixed_d_member_basket_requires_complete_rows_and_does_not_fake_daily_series(self):
        flow_definition = "f62=1d, f164=5d, f174=10d main flow, CNY yuan"
        rows = [
            {"code": "000001", "source": "东方财富", "unit": "CNY yuan",
             "main_flow_field_definition": flow_definition,
             "main_net_1d_cny": 10, "main_net_5d_cny": 100,
             "main_net_10d_cny": 150},
            {"code": "000002", "source": "东方财富", "unit": "CNY yuan",
             "main_flow_field_definition": flow_definition,
             "main_net_1d_cny": -5, "main_net_5d_cny": -25,
             "main_net_10d_cny": 50},
        ]
        basket = aggregate_fixed_member_basket(rows, expected_total=2)
        self.assertTrue(basket["complete"])
        self.assertEqual(basket["composition_basis"], "fixed_at_D")
        self.assertEqual(basket["series_kind"], "current_members_aggregate")
        self.assertEqual(basket["source"], "东方财富板块成分股")
        self.assertEqual(basket["main_net_previous_5d_cny"], 125)
        self.assertIsNone(basket["positive_days_5d"])
        self.assertAlmostEqual(basket["positive_member_ratio_5d"], 0.5)

        incomplete = aggregate_fixed_member_basket(rows[:1], expected_total=2)
        self.assertFalse(incomplete["complete"])
        self.assertIsNone(incomplete["main_net_5d_cny"])
        missing = aggregate_fixed_member_basket(
            [{"code": "000001", "main_net_1d_cny": 10, "main_net_5d_cny": 100,
              "main_net_10d_cny": None}], expected_total=1
        )
        self.assertFalse(missing["complete"])

        unvalidated_source = aggregate_fixed_member_basket(
            [{**row, "source": "新浪"} for row in rows], expected_total=2
        )
        self.assertFalse(unvalidated_source["complete"])
        self.assertIsNone(unvalidated_source["source"])

    def test_missing_popularity_rank_is_not_treated_as_rank_zero(self):
        rows = [
            {"code": "000001", "name": "有热度", "popularity_rank_top100": 8,
             "pct_5d": 5, "pct_1d": 1, "amount_cny": 10, "main_net_1d_cny": 1,
             "main_net_5d_cny": 1},
            {"code": "000002", "name": "無排名", "popularity_rank_top100": None,
             "pct_5d": 20, "pct_1d": 1, "amount_cny": 10, "main_net_1d_cny": 1,
             "main_net_5d_cny": 1},
        ]
        leaders = select_board_leaders(rows, board_complete=True, popularity_available=True)
        hot = next(row for row in leaders["leaders"] if "人气龙头" in row["roles"])
        self.assertEqual(hot["code"], "000001")
        self.assertTrue(leaders["popularity_is_top100_truncated"])


class _FixtureResponse:
    def __init__(self, payload, *, status=200, url="http://fixture.local"):
        self.status = status
        self.text = json.dumps(payload)
        self.url = url


class _FixtureTransport:
    session_dates = [
        (date(2026, 10, day)).isoformat()
        for day in range(1, 21)
        if date(2026, 10, day).weekday() < 5
    ][-10:]

    def __init__(self, mode="success"):
        self.mode = mode
        self.requests_by_path = {}
        self.request_log = []

    def request(self, method, url, *, params=None, json_body=None, timeout=20):
        from urllib.parse import urlparse

        path = urlparse(url).path
        self.requests_by_path[path] = self.requests_by_path.get(path, 0) + 1
        self.request_log.append({"path": path, "params": params or {}, "method": method})
        if path.endswith("/stock/fflow/daykline/get"):
            if self.mode in ("server_error", "eastmoney_fail_sina_success"):
                return _FixtureResponse({"error": "retry fixture"}, status=503, url=url)
            code = params["secid"].split(".", 1)[1]
            rows = [make_kline(day, 100, 70, 30) for day in self.session_dates]
            return _FixtureResponse({"rc": 0, "data": {"code": code, "name": "测试证券", "klines": rows}}, url=url)
        if path.endswith("MoneyFlow.ssl_qsfx_zjlrqs"):
            if self.mode == "eastmoney_fail_sina_success":
                rows = [
                    {
                        "opendate": day, "trade": "10.0", "changeratio": "0.01",
                        "r0_net": "1000", "r0_ratio": "0.02",
                    }
                    for day in reversed(self.session_dates)
                ]
                return _FixtureResponse(rows, url=url)
            return _FixtureResponse([], url=url)
        if path.endswith("/clist/get"):
            page = int(params.get("pn", 1))
            if self.mode == "missing_page" and page == 2:
                return _FixtureResponse({"rc": 0, "data": {"total": 3, "diff": []}}, url=url)
            members = [
                self._member("000001", "人气龙头", -100, 10, 3),
                self._member("000002", "领涨龙头", 500, 20, 4),
                self._member("000003", "资金核心", 800, 5, 2),
            ]
            diff = members[:2] if page == 1 else members[2:]
            return _FixtureResponse({"rc": 0, "data": {"total": 3, "diff": diff}}, url=url)
        if path.endswith("/getAllCurrentList"):
            return _FixtureResponse({
                "data": [{"sc": f"SH{rank:06d}", "rk": rank} for rank in range(1, 101)]
            }, url=url)
        return _FixtureResponse({"error": "not found"}, status=404, url=url)

    @staticmethod
    def _member(code, name, flow5, pct5, pct1):
        # Eastmoney clist fields used by the adapter.
        return {
            "f2": 10.0, "f3": pct1, "f6": 10000000, "f12": code,
            "f13": 0, "f14": name, "f20": 1000000000, "f21": 500000000,
            "f62": flow5 / 5, "f109": pct5, "f124": 1792483200,
            "f160": pct5 / 2, "f164": flow5, "f165": 1,
            "f174": flow5 * 2, "f175": 1, "f184": 1,
        }


class CliIntegrationTests(unittest.TestCase):
    def _run_cli(self, mode="success", replay=False):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            calendar = root / "calendar.json"
            transport = _FixtureTransport(mode)
            calendar.write_text(json.dumps({"trade_dates": transport.session_dates}))
            popularity = root / "popularity.json"
            popularity.write_text(json.dumps(popularity_snapshot("2026-10-20")))
            out = root / "out"
            command = [
                "fetch",
                "--date", "2026-10-20", "--out", str(out), "--stocks", "000001",
                "--boards", "BK0001", "--calendar-json", str(calendar),
                "--popularity-json", str(popularity),
                "--endpoint-base-url", "http://fixture.local",
            ]
            return_code = main(command, transport=transport)
            validation_path = out / "validation.json"
            validation = json.loads(validation_path.read_text()) if validation_path.exists() else None
            raw_files = list((out / "raw").glob("*.json")) if (out / "raw").exists() else []
            replay_result = None
            if replay and return_code == 0:
                replay_out = root / "replay"
                source_text = (out / "normalized" / "board-members.json").read_text()
                replay_code = main([
                    "rank", "--date", "2026-10-20",
                    "--members-json", str(out / "normalized" / "board-members.json"),
                    "--validation-json", str(out / "validation.json"),
                    "--out", str(replay_out),
                ])
                self.assertEqual((out / "normalized" / "board-members.json").read_text(), source_text)
                replay_result = (
                    replay_code,
                    json.loads((replay_out / "validation.json").read_text()),
                )
            return return_code, validation, raw_files, transport.requests_by_path, replay_result, transport.request_log

    def test_cli_success_writes_raw_normalized_and_validation(self):
        result, validation, raw_files, _, replay, _ = self._run_cli(replay=True)
        self.assertEqual(result, 0)
        self.assertTrue(validation["http_success"])
        self.assertTrue(validation["business_complete"])
        self.assertTrue(validation["overall_pass"])
        self.assertGreaterEqual(len(raw_files), 4)
        self.assertEqual(replay[0], 0)
        self.assertTrue(replay[1]["business_complete"])

    def test_cli_missing_member_page_is_nonzero_and_not_business_complete(self):
        result, validation, _, _, _, _ = self._run_cli(mode="missing_page")
        self.assertNotEqual(result, 0)
        self.assertFalse(validation["boards"]["BK0001"]["business_complete"])
        self.assertFalse(validation["overall_pass"])

    def test_cli_retries_each_failed_http_endpoint_at_most_three_times(self):
        result, validation, _, counts, _, _ = self._run_cli(mode="server_error")
        self.assertNotEqual(result, 0)
        self.assertEqual(counts.get("/api/qt/stock/fflow/daykline/get"), 6)
        # One stock request plus one board request, each bounded to three attempts.
        self.assertFalse(validation["overall_pass"])

    def test_cli_uses_whole_sina_series_after_eastmoney_failure(self):
        result, validation, _, counts, _, request_log = self._run_cli(mode="eastmoney_fail_sina_success")
        self.assertEqual(result, 0)
        self.assertFalse(validation["http_success"])
        self.assertTrue(validation["business_complete"])
        stock = validation["stock_funds"]["000001"]
        self.assertEqual(stock["provider"], "新浪")
        self.assertIn(">= CNY 1,000,000", stock["flow_definition"])
        stock_attempts = [
            request for request in request_log
            if request["path"].endswith("/stock/fflow/daykline/get")
            and request["params"].get("secid") == "0.000001"
        ]
        self.assertEqual(len(stock_attempts), 3)

    def test_cli_fails_fast_on_empty_calendar_before_any_network_request(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            calendar = root / "calendar.json"
            calendar.write_text(json.dumps({"data": []}))
            transport = _FixtureTransport()
            out = root / "out"
            result = main([
                "fetch", "--date", "2026-10-20", "--out", str(out),
                "--stocks", "000001", "--calendar-json", str(calendar),
                "--endpoint-base-url", "http://fixture.local",
            ], transport=transport)
            validation = json.loads((out / "validation.json").read_text())
            self.assertNotEqual(result, 0)
            self.assertEqual(transport.request_log, [])
            self.assertEqual(validation["requests"], [])

    def test_rank_refuses_to_overwrite_an_input_validation_file(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            members = root / "members.json"
            members.write_text("[]")
            validation = root / "validation.json"
            original = json.dumps({"sentinel": "must remain unchanged"})
            validation.write_text(original)
            result = main([
                "rank", "--date", "2026-10-20", "--members-json", str(members),
                "--validation-json", str(validation), "--out", str(root),
            ])
            self.assertNotEqual(result, 0)
            self.assertEqual(validation.read_text(), original)

    def test_rank_refuses_to_overwrite_input_validation_through_hardlink(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            members = root / "members.json"
            members.write_text("[]")
            validation = root / "validation.json"
            original = json.dumps({"sentinel": "hardlink source must remain unchanged"})
            validation.write_text(original)
            out = root / "rank-out"
            out.mkdir()
            linked_output = out / "validation.json"
            linked_output.hardlink_to(validation)
            result = main([
                "rank", "--date", "2026-10-20", "--members-json", str(members),
                "--validation-json", str(validation), "--out", str(out),
            ])
            self.assertNotEqual(result, 0)
            self.assertEqual(validation.read_text(), original)
            self.assertEqual(linked_output.read_text(), original)

    def test_rank_accepts_shanghai_date_from_iso_timestamp_member_snapshot(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            members_path = root / "members.json"
            members_path.write_text(json.dumps(normalized_rank_members()))
            validation = root / "source-validation.json"
            validation.write_text(json.dumps(rank_source_validation()))
            result = main([
                "rank", "--date", "2026-10-20", "--members-json", str(members_path),
                "--validation-json", str(validation), "--out", str(root / "rank-out"),
            ])
            rank_validation = json.loads((root / "rank-out" / "validation.json").read_text())
            self.assertEqual(result, 0)
            self.assertTrue(rank_validation["business_complete"])

    def test_rank_binds_validation_coverage_date_and_eastmoney_flow_contract(self):
        cases = []
        bad_validation_date = rank_source_validation()
        bad_validation_date["date"] = "2000-01-01"
        cases.append(("validation-date", normalized_rank_members(), bad_validation_date))

        bad_coverage_date = rank_source_validation()
        bad_coverage_date["boards"]["BK0001"]["coverage"]["as_of"] = "2000-01-01"
        cases.append(("coverage-date", normalized_rank_members(), bad_coverage_date))

        for field, value in (
            ("source", "新浪"),
            ("main_flow_field_definition", "different flow definition"),
            ("unit", "万元"),
        ):
            rows = normalized_rank_members()
            rows[0][field] = value
            cases.append((field, rows, rank_source_validation()))

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for label, rows, source_validation in cases:
                with self.subTest(label=label):
                    members_path = root / f"{label}-members.json"
                    validation_path = root / f"{label}-validation.json"
                    out = root / f"out-{label}"
                    members_path.write_text(json.dumps(rows))
                    validation_path.write_text(json.dumps(source_validation))
                    result = main([
                        "rank", "--date", "2026-10-20", "--members-json", str(members_path),
                        "--validation-json", str(validation_path), "--out", str(out),
                    ])
                    self.assertNotEqual(result, 0)


if __name__ == "__main__":
    unittest.main()
