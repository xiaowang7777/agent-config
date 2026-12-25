# Testcontainers — PostgreSQL / PgVector

## 推荐镜像

```
pgvector/pgvector:pg16    # PostgreSQL 16 + PgVector（匹配生产环境）
postgres:16-alpine        # 不需要向量搜索时使用
```

## 基础用法

```go
//go:build integration

package dao_test

import (
    "context"
    "testing"

    "github.com/stretchr/testify/require"
    "github.com/testcontainers/testcontainers-go"
    "github.com/testcontainers/testcontainers-go/modules/postgres"
)

func TestIntegration_UserDAO_Create(t *testing.T) {
    ctx := context.Background()

    pgContainer, err := postgres.Run(ctx,
        "pgvector/pgvector:pg16",
        postgres.WithDatabase("testdb"),
        postgres.WithUsername("test"),
        postgres.WithPassword("test"),
        postgres.WithInitScripts("testdata/schema.sql"), // 建表 + 初始数据
        postgres.BasicWaitStrategies(),
    )
    require.NoError(t, err)
    defer testcontainers.CleanupContainer(t, pgContainer)

    connStr, err := pgContainer.ConnectionString(ctx, "sslmode=disable")
    require.NoError(t, err)

    // 使用 connStr 初始化 GORM 或 pgx ...
}
```

## 连接 GORM

```go
import (
    "gorm.io/driver/postgres"
    "gorm.io/gorm"
)

connStr, _ := pgContainer.ConnectionString(ctx, "sslmode=disable")
db, err := gorm.Open(postgres.Open(connStr), &gorm.Config{})
require.NoError(t, err)

// 集成测试用自动迁移
db.AutoMigrate(&models.User{}, &models.Character{})
```

## 连接 pgx（直连）

```go
import "github.com/jackc/pgx/v5"

connStr, _ := pgContainer.ConnectionString(ctx, "sslmode=disable")
conn, err := pgx.Connect(ctx, connStr)
require.NoError(t, err)
defer conn.Close(ctx)
```

## 测试套件模式（整套测试共享一个容器）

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

type PostgresSuite struct {
    suite.Suite
    pgContainer *postgres.PostgresContainer
    db          *gorm.DB
}

func (s *PostgresSuite) SetupSuite() {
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
}

func (s *PostgresSuite) TearDownSuite() {
    testcontainers.TerminateContainer(s.pgContainer)
}

func (s *PostgresSuite) TearDownTest() {
    // 每个测试后清理数据，保持隔离
    s.db.Exec("TRUNCATE TABLE users, characters RESTART IDENTITY CASCADE")
}

func (s *PostgresSuite) TestCreateUser() {
    dao := NewUserDAO(s.db)
    user, err := dao.Create(context.Background(), &models.User{Name: "Alice"})
    s.NoError(err)
    s.NotZero(user.ID)
}

func TestPostgresIntegration(t *testing.T) {
    suite.Run(t, new(PostgresSuite))
}
```

## PgVector 使用

```go
// 确保 schema.sql 中包含：
// CREATE EXTENSION IF NOT EXISTS vector;
// CREATE TABLE embeddings (id SERIAL PRIMARY KEY, vec vector(1536));

// 查询示例（pgx）
row := conn.QueryRow(ctx,
    "SELECT id FROM embeddings ORDER BY vec <=> $1 LIMIT 1",
    pgvector.NewVector(queryVec),
)
```

## 初始化脚本（testdata/schema.sql）

```sql
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS users (
    id         BIGSERIAL PRIMARY KEY,
    name       VARCHAR(255) NOT NULL,
    email      VARCHAR(255) UNIQUE,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS characters (
    id          BIGSERIAL PRIMARY KEY,
    user_id     BIGINT REFERENCES users(id),
    name        VARCHAR(255),
    embedding   vector(1536),
    created_at  TIMESTAMPTZ DEFAULT NOW()
);
```

## 等待策略（更精确）

```go
// SQL 连接就绪（最稳健，推荐）
wait.ForSQL("5432/tcp", "pgx", func(host string, port nat.Port) string {
    return fmt.Sprintf("postgres://test:test@%s:%s/testdb?sslmode=disable", host, port.Port())
})

// 或组合策略
wait.ForAll(
    wait.ForListeningPort("5432/tcp"),
    wait.ForLog("database system is ready to accept connections"),
).WithDeadline(30 * time.Second)
```

## 连接字符串附加参数

```go
// 附加多个参数
connStr, _ := pgContainer.ConnectionString(ctx, "sslmode=disable", "TimeZone=UTC")
```
