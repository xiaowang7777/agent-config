# Testcontainers — MySQL / MariaDB

## 安装

```bash
go get github.com/testcontainers/testcontainers-go/modules/mysql
```

## 推荐镜像

```
mysql:8.0          # MySQL 8（推荐，生产常用）
mysql:8.4          # MySQL 8.4 LTS
mariadb:11         # MariaDB 11（MySQL 兼容）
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
    tcmysql "github.com/testcontainers/testcontainers-go/modules/mysql"
)

func TestIntegration_OrderDAO_Create(t *testing.T) {
    ctx := context.Background()

    mysqlContainer, err := tcmysql.Run(ctx,
        "mysql:8.0",
        tcmysql.WithDatabase("testdb"),
        tcmysql.WithUsername("test"),
        tcmysql.WithPassword("test"),
        tcmysql.WithScripts("testdata/schema.sql"), // 初始化脚本
    )
    require.NoError(t, err)
    defer testcontainers.CleanupContainer(t, mysqlContainer)

    connStr, err := mysqlContainer.ConnectionString(ctx)
    require.NoError(t, err)
    // connStr 格式: test:test@tcp(localhost:PORT)/testdb

    // 使用 connStr 初始化 GORM 或 database/sql ...
}
```

## 连接 GORM

```go
import (
    "gorm.io/driver/mysql"
    "gorm.io/gorm"
)

connStr, _ := mysqlContainer.ConnectionString(ctx)
// GORM 需要附加参数
dsn := connStr + "?charset=utf8mb4&parseTime=True&loc=Local"
db, err := gorm.Open(mysql.Open(dsn), &gorm.Config{})
require.NoError(t, err)

db.AutoMigrate(&models.Order{})
```

## 连接 database/sql（标准库）

```go
import (
    "database/sql"
    _ "github.com/go-sql-driver/mysql"
)

connStr, _ := mysqlContainer.ConnectionString(ctx)
db, err := sql.Open("mysql", connStr)
require.NoError(t, err)
defer db.Close()
```

## 测试套件模式

```go
//go:build integration

package dao_test

import (
    "context"
    "testing"

    "github.com/stretchr/testify/suite"
    "github.com/testcontainers/testcontainers-go"
    tcmysql "github.com/testcontainers/testcontainers-go/modules/mysql"
    mysqldriver "gorm.io/driver/mysql"
    "gorm.io/gorm"
)

type MySQLSuite struct {
    suite.Suite
    mysqlContainer *tcmysql.MySQLContainer
    db             *gorm.DB
}

func (s *MySQLSuite) SetupSuite() {
    ctx := context.Background()

    var err error
    s.mysqlContainer, err = tcmysql.Run(ctx,
        "mysql:8.0",
        tcmysql.WithDatabase("testdb"),
        tcmysql.WithUsername("test"),
        tcmysql.WithPassword("test"),
        tcmysql.WithScripts("testdata/schema.sql"),
    )
    s.Require().NoError(err)

    connStr, _ := s.mysqlContainer.ConnectionString(ctx)
    dsn := connStr + "?charset=utf8mb4&parseTime=True&loc=Local"
    s.db, err = gorm.Open(mysqldriver.Open(dsn), &gorm.Config{})
    s.Require().NoError(err)
}

func (s *MySQLSuite) TearDownSuite() {
    testcontainers.TerminateContainer(s.mysqlContainer)
}

func (s *MySQLSuite) TearDownTest() {
    // 每个测试后清理数据
    s.db.Exec("SET FOREIGN_KEY_CHECKS = 0")
    s.db.Exec("TRUNCATE TABLE orders")
    s.db.Exec("TRUNCATE TABLE order_items")
    s.db.Exec("SET FOREIGN_KEY_CHECKS = 1")
}

func (s *MySQLSuite) TestCreateOrder() {
    dao := NewOrderDAO(s.db)
    order, err := dao.Create(context.Background(), &models.Order{Amount: 100})
    s.NoError(err)
    s.NotZero(order.ID)
}

func TestMySQLIntegration(t *testing.T) {
    suite.Run(t, new(MySQLSuite))
}
```

## 初始化脚本（testdata/schema.sql）

```sql
CREATE TABLE IF NOT EXISTS orders (
    id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    user_id    BIGINT UNSIGNED NOT NULL,
    amount     DECIMAL(10, 2) NOT NULL DEFAULT 0,
    status     TINYINT NOT NULL DEFAULT 0 COMMENT '0=pending,1=paid,2=cancelled',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX      idx_user_id (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS order_items (
    id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    order_id   BIGINT UNSIGNED NOT NULL,
    sku        VARCHAR(64) NOT NULL,
    quantity   INT NOT NULL DEFAULT 1,
    price      DECIMAL(10, 2) NOT NULL,
    FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

## MariaDB 替换

将镜像替换为 `mariadb:11`，其余 API 完全相同：

```go
mysqlContainer, err := tcmysql.Run(ctx, "mariadb:11",
    tcmysql.WithDatabase("testdb"),
    tcmysql.WithUsername("test"),
    tcmysql.WithPassword("test"),
)
```

## 等待策略（手动指定）

MySQL 模块内置了等待策略，通常无需额外配置。如需自定义：

```go
import (
    "github.com/testcontainers/testcontainers-go"
    "github.com/testcontainers/testcontainers-go/wait"
)

req := testcontainers.ContainerRequest{
    Image:        "mysql:8.0",
    ExposedPorts: []string{"3306/tcp"},
    Env: map[string]string{
        "MYSQL_DATABASE": "testdb",
        "MYSQL_USER":     "test",
        "MYSQL_PASSWORD": "test",
        "MYSQL_ROOT_PASSWORD": "root",
    },
    WaitingFor: wait.ForAll(
        wait.ForListeningPort("3306/tcp"),
        wait.ForLog("port: 3306  MySQL Community Server"),
    ).WithDeadline(60 * time.Second),
}
```

## 常见问题

**Q: 连接报 `Error 1049: Unknown database`**
确认 `WithDatabase` 参数与初始化脚本中的数据库名一致。

**Q: 中文乱码**
DSN 必须加 `charset=utf8mb4`：
```go
dsn := connStr + "?charset=utf8mb4&parseTime=True&loc=Local"
```

**Q: 外键约束导致 TRUNCATE 失败**
```go
s.db.Exec("SET FOREIGN_KEY_CHECKS = 0")
// TRUNCATE ...
s.db.Exec("SET FOREIGN_KEY_CHECKS = 1")
```
