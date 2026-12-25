# Testcontainers — RocketMQ

RocketMQ 无官方 testcontainers module，使用通用容器 API 启动。

## 推荐镜像

```
apache/rocketmq:5.1.4    # RocketMQ 5.x（推荐）
apache/rocketmq:4.9.7    # RocketMQ 4.x（如生产使用 4.x 请保持一致）
```

## 架构说明

RocketMQ 集成测试需要启动两个容器：
- **NameServer**：服务发现，端口 9876
- **Broker**：消息存储和转发，端口 10911（内部）+ 10912（高可用）

## 完整启动示例

```go
//go:build integration

package subscriber_test

import (
    "context"
    "fmt"
    "testing"
    "time"

    "github.com/stretchr/testify/require"
    "github.com/testcontainers/testcontainers-go"
    "github.com/testcontainers/testcontainers-go/wait"
    "github.com/testcontainers/testcontainers-go/network"
)

type RocketMQCluster struct {
    nameserver testcontainers.Container
    broker     testcontainers.Container
    Addr       string // NameServer 地址，格式: host:port
}

func startRocketMQ(ctx context.Context, t *testing.T) *RocketMQCluster {
    t.Helper()

    // 创建共享网络（broker 需要通过网络内部名称连接 nameserver）
    net, err := network.New(ctx)
    require.NoError(t, err)
    t.Cleanup(func() { net.Remove(ctx) })

    // 1. 启动 NameServer
    nsContainer, err := testcontainers.GenericContainer(ctx, testcontainers.GenericContainerRequest{
        ContainerRequest: testcontainers.ContainerRequest{
            Image:        "apache/rocketmq:5.1.4",
            ExposedPorts: []string{"9876/tcp"},
            Cmd:          []string{"mqnamesrv"},
            Networks:     []string{net.Name},
            NetworkAliases: map[string][]string{
                net.Name: {"namesrv"},
            },
            WaitingFor: wait.ForAll(
                wait.ForListeningPort("9876/tcp"),
                wait.ForLog("The Name Server boot success"),
            ).WithDeadline(60 * time.Second),
        },
        Started: true,
    })
    require.NoError(t, err)
    t.Cleanup(func() { testcontainers.TerminateContainer(nsContainer) })

    // 2. 启动 Broker
    brokerContainer, err := testcontainers.GenericContainer(ctx, testcontainers.GenericContainerRequest{
        ContainerRequest: testcontainers.ContainerRequest{
            Image:        "apache/rocketmq:5.1.4",
            ExposedPorts: []string{"10911/tcp"},
            Cmd:          []string{"mqbroker", "-n", "namesrv:9876"},
            Networks:     []string{net.Name},
            Env: map[string]string{
                "JAVA_OPT_EXT": "-Xms256m -Xmx256m",
            },
            WaitingFor: wait.ForAll(
                wait.ForListeningPort("10911/tcp"),
                wait.ForLog("boot success"),
            ).WithDeadline(90 * time.Second),
        },
        Started: true,
    })
    require.NoError(t, err)
    t.Cleanup(func() { testcontainers.TerminateContainer(brokerContainer) })

    // 获取 NameServer 映射地址
    host, _ := nsContainer.Host(ctx)
    nsPort, _ := nsContainer.MappedPort(ctx, "9876/tcp")

    return &RocketMQCluster{
        nameserver: nsContainer,
        broker:     brokerContainer,
        Addr:       fmt.Sprintf("%s:%s", host, nsPort.Port()),
    }
}
```

## 集成测试使用

```go
func TestIntegration_MessageProducer(t *testing.T) {
    ctx := context.Background()
    cluster := startRocketMQ(ctx, t)

    // 用 cluster.Addr 初始化 RocketMQ producer
    producer, err := rocketmq.NewProducer(
        producer.WithNameServer([]string{cluster.Addr}),
        producer.WithGroupName("test-group"),
    )
    require.NoError(t, err)
    require.NoError(t, producer.Start())
    defer producer.Shutdown()

    // 发送消息
    msg := &primitive.Message{
        Topic: "test-topic",
        Body:  []byte("hello"),
    }
    result, err := producer.SendSync(ctx, msg)
    require.NoError(t, err)
    require.Equal(t, primitive.SendOK, result.Status)
}
```

## 测试套件模式

```go
//go:build integration

type RocketMQSuite struct {
    suite.Suite
    cluster  *RocketMQCluster
    producer rocketmq.Producer
}

func (s *RocketMQSuite) SetupSuite() {
    ctx := context.Background()
    s.cluster = startRocketMQ(ctx, s.T())

    var err error
    s.producer, err = rocketmq.NewProducer(
        producer.WithNameServer([]string{s.cluster.Addr}),
        producer.WithGroupName("test-group"),
    )
    s.Require().NoError(err)
    s.Require().NoError(s.producer.Start())
}

func (s *RocketMQSuite) TearDownSuite() {
    s.producer.Shutdown()
    // 容器由 t.Cleanup 自动清理
}

func TestRocketMQIntegration(t *testing.T) {
    suite.Run(t, new(RocketMQSuite))
}
```

## 注意事项

**内存配置**：RocketMQ 默认 JVM 堆内存较大，测试环境建议通过环境变量限制：
```go
Env: map[string]string{
    "JAVA_OPT_EXT": "-Xms256m -Xmx256m -Xmn128m",
},
```

**Broker 连接本地客户端**：Broker 向 NameServer 注册的地址是容器内部地址，外部客户端直连 Broker 时可能遇到地址不可达问题。通常集成测试只测试 Producer → NameServer → Broker 的发送路径，Consumer 侧可酌情使用简化方案。

**RocketMQ 4.x vs 5.x**：如生产环境使用 4.x，请同步使用 `apache/rocketmq:4.9.7` 镜像避免版本差异。
