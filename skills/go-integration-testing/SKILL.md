---
name: go-integration-testing
description: "Go 集成测试最佳实践：模块间交互测试、真实数据库（testcontainers）、测试套件模式、CI 隔离。编写 Go 集成测试时激活。"
---

# Go 集成测试最佳实践

集成测试验证**模块间的协作**：DAO 能否正确与数据库交互、Service 能否正确调用多个 DAO、缓存失效后能否正确回源。

## 定义与范围

| 测试目标 | 属于集成测试 | 不属于集成测试 |
|---------|------------|--------------|
| DAO 写入/读取数据库 | ✅ | |
| Service 调用多个 DAO | ✅ | |
| 缓存穿透/回源逻辑 | ✅ | |
| 消息发布/消费 | ✅ | |
| 单函数的业务逻辑 | | ✅（单元测试） |
| HTTP 接口的完整用户流程 | | ✅（E2E 测试） |

---

## 文件规范

### 命名与位置

```
internal/
├── dao/
│   ├── user.go
│   ├── user_test.go                 # 单元测试（mock db）
│   └── user_integration_test.go     # 集成测试（真实数据库）
├── service/
│   ├── subscription.go
│   ├── subscription_test.go
│   └── subscription_integration_test.go
└── cache/
    ├── user_cache.go
    └── user_cache_integration_test.go
```

### Build Tag（必须）

```go
//go:build integration

package dao_test  // 使用外部测试包，只测试公开接口
```

### 测试函数命名

```go
// 格式: TestIntegration_{模块}_{场景}
func TestIntegration_UserDAO_CreateAndFind(t *testing.T) {}
func TestIntegration_UserDAO_UpdateNotFound(t *testing.T) {}
func TestIntegration_SubscriptionService_CreateWithPayment(t *testing.T) {}
```

---

## 数据库设置

**原则：禁止 Mock 数据库，使用 testcontainers 启动真实容器。**

详细 testcontainers 用法参见 skill ：`testcontainers-go`

### 快速参考

```go
//go:build integration

package dao_test

import (
    "context"
    "testing"

    "github.com/stretchr/testify/require"
    "github.com/testcontainers/testcontainers-go"
    "github.com/testcontainers/testcontainers-go/modules/postgres"
    "gorm.io/driver/postgres"
    "gorm.io/gorm"
)

func TestIntegration_UserDAO_Create(t *testing.T) {
    ctx := context.Background()

    pgContainer, err := postgres.Run(ctx,
        "pgvector/pgvector:pg16",
        postgres.WithDatabase("testdb"),
        postgres.WithUsername("test"),
        postgres.WithPassword("test"),
        postgres.WithInitScripts("testdata/schema.sql"),
        postgres.BasicWaitStrategies(),
    )
    require.NoError(t, err)
    defer testcontainers.CleanupContainer(t, pgContainer)

    connStr, _ := pgContainer.ConnectionString(ctx, "sslmode=disable")
    db, err := gorm.Open(postgresdriver.Open(connStr), &gorm.Config{})
    require.NoError(t, err)

    dao := NewUserDAO(db)
    user, err := dao.Create(ctx, &models.User{Name: "Alice"})
    require.NoError(t, err)
    require.NotZero(t, user.ID)
}
```

---

## 测试套件模式（推荐）

整个套件复用一个容器，每个 Test 前清空数据：

```go
//go:build integration

package dao_test

import (
    "context"
    "testing"

    "github.com/stretchr/testify/suite"
    "github.com/testcontainers/testcontainers-go"
    "github.com/testcontainers/testcontainers-go/modules/postgres"
    postgresdriver "gorm.io/driver/postgres"
    "gorm.io/gorm"
)

type UserDAOSuite struct {
    suite.Suite
    pgContainer *postgres.PostgresContainer
    db          *gorm.DB
    dao         *UserDAO
}

func (s *UserDAOSuite) SetupSuite() {
    ctx := context.Background()

    var err error
    s.pgContainer, err = postgres.Run(ctx,
        "pgvector/pgvector:pg16",
        postgres.WithDatabase("testdb"),
        postgres.WithUsername("test"),
        postgres.WithPassword("test"),
        postgres.WithInitScripts("testdata/schema.sql"),
        postgres.BasicWaitStrategies(),
    )
    s.Require().NoError(err)

    connStr, _ := s.pgContainer.ConnectionString(ctx, "sslmode=disable")
    s.db, err = gorm.Open(postgresdriver.Open(connStr), &gorm.Config{})
    s.Require().NoError(err)

    s.dao = NewUserDAO(s.db)
}

func (s *UserDAOSuite) TearDownSuite() {
    testcontainers.TerminateContainer(s.pgContainer)
}

func (s *UserDAOSuite) TearDownTest() {
    // 关键：每个测试后清理数据，保证隔离
    s.db.Exec("TRUNCATE TABLE users RESTART IDENTITY CASCADE")
}

func (s *UserDAOSuite) TestCreate_Success() {
    user, err := s.dao.Create(context.Background(), &models.User{Name: "Alice"})
    s.NoError(err)
    s.NotZero(user.ID)
    s.Equal("Alice", user.Name)
}

func (s *UserDAOSuite) TestCreate_DuplicateEmail_ReturnsError() {
    ctx := context.Background()
    _, err := s.dao.Create(ctx, &models.User{Email: "a@example.com"})
    s.NoError(err)
    _, err = s.dao.Create(ctx, &models.User{Email: "a@example.com"})
    s.Error(err) // 唯一约束
}

func TestUserDAO(t *testing.T) {
    suite.Run(t, new(UserDAOSuite))
}
```

---

## 缓存集成测试

同时启动 DB + Redis，测试缓存与数据库的协作：

```go
//go:build integration

type CacheServiceSuite struct {
    suite.Suite
    pgContainer    *postgres.PostgresContainer
    redisContainer *tcredis.RedisContainer
    svc            *UserCacheService
}

func (s *CacheServiceSuite) SetupSuite() {
    ctx := context.Background()

    // 并行启动两个容器（节省时间）
    var pgErr, redisErr error
    var wg sync.WaitGroup

    wg.Add(2)
    go func() {
        defer wg.Done()
        s.pgContainer, pgErr = postgres.Run(ctx, "pgvector/pgvector:pg16", ...)
    }()
    go func() {
        defer wg.Done()
        s.redisContainer, redisErr = tcredis.Run(ctx, "redis:7-alpine")
    }()
    wg.Wait()

    s.Require().NoError(pgErr)
    s.Require().NoError(redisErr)

    // 初始化 service
    connStr, _ := s.pgContainer.ConnectionString(ctx, "sslmode=disable")
    endpoint, _ := s.redisContainer.Endpoint(ctx, "")
    s.svc = NewUserCacheService(connStr, endpoint)
}

func (s *CacheServiceSuite) TestGetUser_HitCache() {
    ctx := context.Background()
    // 先写入，再读取，验证缓存命中
    user := s.svc.CreateUser(ctx, "Bob")
    cached, err := s.svc.GetUser(ctx, user.ID)
    s.NoError(err)
    s.Equal(user.ID, cached.ID)
    // 验证确实从 cache 读取（可通过 Redis GET 命令验证 key 存在）
}
```

---

## HTTP 客户端集成测试（外部 API）

测试与外部 HTTP 服务的交互时使用 `httptest`：

```go
//go:build integration

func TestIntegration_AIClient_GenerateContent(t *testing.T) {
    // 启动 mock HTTP 服务器代替真实外部 API
    server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
        w.Header().Set("Content-Type", "application/json")
        json.NewEncoder(w).Encode(map[string]string{"text": "hello"})
    }))
    defer server.Close()

    client := NewAIClient(server.URL)
    resp, err := client.Generate(context.Background(), "prompt")
    require.NoError(t, err)
    require.Equal(t, "hello", resp.Text)
}
```

---

## 测试数据管理

### testdata/ 目录规范

```
internal/dao/
├── user.go
├── user_integration_test.go
└── testdata/
    ├── schema.sql          # 建表语句
    └── seed.sql            # 可选：初始种子数据
```

### schema.sql 要点

```sql
-- 幂等：支持多次执行
CREATE TABLE IF NOT EXISTS users (
    id         BIGSERIAL PRIMARY KEY,
    name       VARCHAR(255) NOT NULL,
    email      VARCHAR(255) UNIQUE,
    created_at TIMESTAMPTZ DEFAULT NOW()
);
-- 注意：集成测试不要在 schema.sql 插入数据
-- 每个测试应自己构造所需数据
```

### 工厂函数（避免重复构造）

```go
// testdata/factories.go（或 test_helpers_test.go）
//go:build integration

func createTestUser(t *testing.T, db *gorm.DB, opts ...func(*models.User)) *models.User {
    t.Helper()
    user := &models.User{
        Name:  "TestUser",
        Email: fmt.Sprintf("test-%d@example.com", time.Now().UnixNano()),
    }
    for _, opt := range opts {
        opt(user)
    }
    require.NoError(t, db.Create(user).Error)
    return user
}

// 使用
user := createTestUser(t, s.db, func(u *models.User) {
    u.Name = "Alice"
})
```

---

## CI/CD 配置

### GitHub Actions

```yaml
integration-tests:
  runs-on: ubuntu-latest
  services:
    # 如果不用 testcontainers，可用 services；
    # 推荐 testcontainers（配置即代码，无需外部依赖）

  steps:
    - uses: actions/checkout@v4
    - uses: actions/setup-go@v5
      with:
        go-version: '1.25'

    # testcontainers 需要 Docker（ubuntu-latest 已内置）
    - name: Run Integration Tests
      run: go test ./... -tags integration -v -timeout 120s
```

### 本地运行

```bash
# 需要 Docker 运行中
go test ./... -tags integration -v -timeout 120s

# 指定包
go test ./internal/dao/... -tags integration -v

# 查看覆盖率
go test ./... -tags integration -coverprofile=coverage-integration.out
go tool cover -func=coverage-integration.out
```

---

## 常见错误

**× 在集成测试中 Mock 数据库**
```go
// 错误：Mock 无法发现真实的 SQL 错误、约束冲突
mockDB.On("Create").Return(nil)
```

**✓ 使用真实数据库**
```go
// 正确：真实容器，测试真实行为
pgContainer, _ := postgres.Run(ctx, "pgvector/pgvector:pg16", ...)
```

**× 测试间共享数据状态**
```go
// 错误：TestA 创建的数据影响 TestB
```

**✓ TearDownTest 清理**
```go
func (s *Suite) TearDownTest() {
    s.db.Exec("TRUNCATE TABLE users RESTART IDENTITY CASCADE")
}
```
