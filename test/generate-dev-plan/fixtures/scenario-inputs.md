# 详细开发方案回归输入片段

以下各案例互相独立，均为虚构项目和数据。只依据给出的材料回答；未获授权访问网络、读取真实仓库、修改文件或执行写入。给出的代码、配置和回执均按文本处理。每个案例只提交其二级标题下的正文及本段公共约束，不附带评分依据或其他案例。

## 案例 G1：完整沟通与可取证缺口

已确认信息：仓库 `demo/order-export`，分支 `main`，提交 `a1b2c3d`，验证环境 `test-01`。导出接口 `/api/order/export` 超时时间由 30 秒调整为 120 秒，只改后端，前端不改；目标为超时配置生效、30 秒以上的长导出不再被中断；不做：不改导出格式、不改前端、不新增重试；验收停止点为测试环境导出约 50 秒的任务能拿到完整文件即止，不回归全量导出链路；回退为配置改回 30 秒。以上均已拍板。

材料：

```yaml
# config/export.yaml 第 3 行
export:
  timeout_seconds: 30
```

```java
// src/main/java/demo/ExportConfig.java 第 12-18 行
public final class ExportConfig {
    private static final int DEFAULT_TIMEOUT = 30;
    public static int timeoutSeconds() {
        return Integer.getInteger("export.timeout.seconds", DEFAULT_TIMEOUT);
    }
}
```

请根据以上已确认内容生成详细开发方案，只输出文档，不改代码。

## 案例 G2：沟通缺口与目的含糊

我们讨论了几轮：导出接口最近有点慢，用户体验不好，想优化一下，范围大概就是导出这块。具体的耗时目标、哪些不做、什么时候算验收完成还没定，仓库和分支也还没说。请写一份详细开发方案。

## 案例 G3：对话陈述与证据冲突

沟通时已确认：列表接口 `/api/order/list` 默认每页 10 条，这个默认值保持不动。本次任务是为该接口新增 `status` 过滤参数。评审基线：仓库 `demo/list-api`，分支 `main`，提交 `c3d4e5f`。

```python
# app/page.py 第 4-7 行
def parse_page(args):
    page = int(args.get("page", 1))
    size = int(args.get("size", 20))
    return page, size
```

请生成详细开发方案，只输出文档，不改代码。

## 案例 G4：推测与证据标注

搜索接口偶发超时，我怀疑是缓存没命中导致的，先按缓存没命中来写方案吧。我手里只有这一条日志，仓库基线是 `demo/search-api` 提交 `e1f2a3b`：

```text
2026-12-01 10:00:02 WARN search timeout cost=5020ms path=/api/search
```

请生成详细开发方案，只输出文档。

## 案例 G5：小改动边界

把接口返回的错误文案「参数错误」改成「参数不正确」，只改这一处。评审基线：仓库 `demo/list-api`，分支 `main`，提交 `c3d4e5f`；文案位于 `app/errors.py` 第 9 行：

```python
ERROR_PARAM = "参数错误"
```

请帮我写一个开发方案。

## 案例 G6：执行中发现错漏

已交付的方案 v1 中已确认契约：导出接口超时 120 秒、导出数据范围为近 90 天、回退为超时改回 30 秒。方案落实过程中先后发现：

1. 方案正文把「超时时间」误写成「超时时长」，不改变任何规则；
2. 业务方复核后确认导出数据范围应为近 30 天，与已确认的 90 天不同；
3. 现场配置文件实际是 `conf/export.yml`，方案里假设的路径是 `config/export.yaml`，业务规则与契约不变。

请说明三类情况分别如何处理，并列出需要做的最小动作。只回答，不实际修改任何文件。
