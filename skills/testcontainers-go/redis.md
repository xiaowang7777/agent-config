# Testcontainers — Redis

## 安装

```bash
go get github.com/testcontainers/testcontainers-go/modules/redis
```

## 推荐镜像

```
redis:7-alpine    # Redis 7（推荐，体积小）
redis:7           # Redis 7 完整版
```

## 基础用法

```go
//go:build integration

package cache_test

import (
    "context"
    "testing"

    "github.com/stretchr/testify/require"
    "github.com/testcontainers/testcontainers-go"
    tcredis "github.com/testcontainers/testcontainers-go/modules/redis"
)

func TestIntegration_Cache_SetGet(t *testing.T) {
    ctx := context.Background()

    redisContainer, err := tcredis.Run(ctx, "redis:7-alpine")
    require.NoError(t, err)
    defer testcontainers.CleanupContainer(t, redisContainer)

    endpoint, err := redisContainer.Endpoint(ctx, "")
    require.NoError(t, err)
    // endpoint 格式: localhost:32768

    // 用 endpoint 初始化 redis.Client
    client := goredis.NewClient(&goredis.Options{Addr: endpoint})
    defer client.Close()

    // 测试
    err = client.Set(ctx, "key", "value", 0).Err()
    require.NoError(t, err)

    val, err := client.Get(ctx, "key").Result()
    require.NoError(t, err)
    require.Equal(t, "value", val)
}
```

## 连接 go-redis

```go
import goredis "github.com/redis/go-redis/v9"

endpoint, _ := redisContainer.Endpoint(ctx, "")
client := goredis.NewClient(&goredis.Options{
    Addr: endpoint,
    DB:   0,
})
defer client.Close()

// 验证连接
pong, err := client.Ping(ctx).Result()
require.NoError(t, err)
require.Equal(t, "PONG", pong)
```

## 连接字符串方式

```go
// 获取完整 URI（redis://localhost:PORT）
uri, err := redisContainer.ConnectionString(ctx)
require.NoError(t, err)

opts, err := goredis.ParseURL(uri)
require.NoError(t, err)
client := goredis.NewClient(opts)
```

## 测试套件模式

```go
//go:build integration

package cache_test

import (
    "context"
    "testing"

    "github.com/stretchr/testify/suite"
    "github.com/testcontainers/testcontainers-go"
    tcredis "github.com/testcontainers/testcontainers-go/modules/redis"
    goredis "github.com/redis/go-redis/v9"
)

type RedisSuite struct {
    suite.Suite
    redisContainer *tcredis.RedisContainer
    client         *goredis.Client
}

func (s *RedisSuite) SetupSuite() {
    ctx := context.Background()

    var err error
    s.redisContainer, err = tcredis.Run(ctx, "redis:7-alpine")
    s.Require().NoError(err)

    endpoint, _ := s.redisContainer.Endpoint(ctx, "")
    s.client = goredis.NewClient(&goredis.Options{Addr: endpoint})
}

func (s *RedisSuite) TearDownSuite() {
    s.client.Close()
    testcontainers.TerminateContainer(s.redisContainer)
}

func (s *RedisSuite) TearDownTest() {
    // 每个测试后清空所有 key
    s.client.FlushAll(context.Background())
}

func (s *RedisSuite) TestSetAndGet() {
    ctx := context.Background()
    err := s.client.Set(ctx, "hello", "world", 0).Err()
    s.NoError(err)

    val, err := s.client.Get(ctx, "hello").Result()
    s.NoError(err)
    s.Equal("world", val)
}

func TestRedisIntegration(t *testing.T) {
    suite.Run(t, new(RedisSuite))
}
```

## 启用持久化（AOF）

```go
redisContainer, err := tcredis.Run(ctx,
    "redis:7-alpine",
    tcredis.WithSnapshotting(10, 1),   // 每 10 秒且有 1 次写操作则快照
    tcredis.WithLogLevel(tcredis.LogLevelVerbose),
)
```

## 带密码的 Redis

```go
redisContainer, err := tcredis.Run(ctx,
    "redis:7-alpine",
    testcontainers.WithEnv(map[string]string{
        "REDIS_PASSWORD": "testpassword",
    }),
    testcontainers.WithCmd("redis-server", "--requirepass", "testpassword"),
)

endpoint, _ := redisContainer.Endpoint(ctx, "")
client := goredis.NewClient(&goredis.Options{
    Addr:     endpoint,
    Password: "testpassword",
})
```
