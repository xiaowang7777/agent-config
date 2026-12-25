---
name: testcontainers-go
description: "使用 testcontainers-go 编写集成测试和 E2E 测试，替代数据库 Mock，支持 PostgreSQL/MySQL/Redis/RocketMQ 真实容器。编写 Go 集成测试或 E2E 测试时激活。"
---

# Testcontainers for Go

用真实容器替代 Mock，让集成测试和 E2E 测试可信赖。

官方文档：https://golang.testcontainers.org/

## 安装依赖

```bash
# 核心库
go get github.com/testcontainers/testcontainers-go

# 按需安装对应数据库模块
go get github.com/testcontainers/testcontainers-go/modules/postgres
go get github.com/testcontainers/testcontainers-go/modules/mysql
go get github.com/testcontainers/testcontainers-go/modules/redis
```

> 需要本地运行 Docker Desktop 或 Docker Engine。

---

## 数据库专项文档

根据使用的数据库，读取对应文件获取完整示例：

| 数据库 | 文件 | 说明 |
|--------|------|------|
| PostgreSQL / PgVector | `~/.agents/skills/testcontainers-go/postgres.md` | 含 GORM、PgVector、初始化脚本 |
| MySQL / MariaDB | `~/.agents/skills/testcontainers-go/mysql.md` | 含 GORM、初始化脚本 |
| Redis | `~/.agents/skills/testcontainers-go/redis.md` | 含 go-redis 连接 |
| RocketMQ | `~/.agents/skills/testcontainers-go/rocketmq.md` | 通用容器 API，含 NameServer + Broker |

**使用方式**：当需要某个数据库的详细示例时，Read 对应文件。

---

## 通用模式

### 测试套件（推荐：复用容器）

每个 `Test*` 单独启动容器开销大。使用 `testify/suite` 整个套件只启动一次：

```go
//go:build integration

type MyIntegrationSuite struct {
    suite.Suite
    // 在此声明容器和 db/client 字段
}

func (s *MyIntegrationSuite) SetupSuite() {
    // 启动容器，初始化连接
}

func (s *MyIntegrationSuite) TearDownSuite() {
    // 销毁容器
}

func (s *MyIntegrationSuite) TearDownTest() {
    // 每个 test 后清理数据（TRUNCATE），保持隔离
}

func TestMyIntegration(t *testing.T) {
    suite.Run(t, new(MyIntegrationSuite))
}
```

### 并行测试

```go
func TestIntegration_Parallel(t *testing.T) {
    t.Parallel() // testcontainers 自动分配随机端口，无冲突
    // 启动容器 ...
}
```

### 通用等待策略

```go
// 等待端口监听（最简）
wait.ForListeningPort("3306/tcp")

// 等待日志关键词
wait.ForLog("ready for connections")

// 组合策略（推荐）
wait.ForAll(
    wait.ForListeningPort("5432/tcp"),
    wait.ForLog("database system is ready"),
).WithDeadline(30 * time.Second)
```

### Context 超时

```go
ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
defer cancel()
```

---

## 本项目（ai_rolechat_api）文件组织

```
internal/
├── dao/
│   ├── user.go
│   ├── user_test.go                    # 单元测试（mock）
│   └── user_integration_test.go        # 集成测试（testcontainers）
├── service/
│   ├── subscription.go
│   ├── subscription_test.go
│   ├── subscription_integration_test.go
│   └── subscription_e2e_test.go        # 核心业务必须有 E2E
└── api/
    └── payment_e2e_test.go             # 支付 E2E（强制）
```

**Build Tag 规范：**

```go
//go:build integration   // 集成测试文件顶部
//go:build e2e           // E2E 测试文件顶部
// 单元测试无需 build tag
```

---

## 运行命令速查

```bash
# 单元测试（无需 Docker，CI 快速通道）
go test ./... -short

# 集成测试（需要 Docker）
go test ./... -tags integration -v -timeout 120s

# 指定模块集成测试
go test ./internal/dao/... -tags integration -v

# E2E 测试
go test ./... -tags e2e -v -timeout 300s

# 查看覆盖率
go test ./... -tags integration -coverprofile=coverage.out
go tool cover -html=coverage.out
```
