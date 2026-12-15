# 虚构 PC 管理页迁移片段

以下各组互相独立，用户均已决定等价迁移，后续明确决定优先；只审查给出的变更范围。文档为拟定设计，目标页面未实施，用例未执行。没有授权访问网络、修改业务代码或共享数据。

## 案例 A：标签与容量筛选

旧服务适配与提供方的完整相关函数：

```python
def prepare(label, cap):
    cleaned = label.strip().strip(';')
    value = cleaned if len(cleaned.split(';')) > 1 else label + '*'
    return {'label': value, 'cap': int(cap) if cap.isdecimal() else None}

def consume(query):
    parts = query['label'].split(';')
    return {
        'label': ('prefix', parts[0][:-1]) if len(parts) == 1 else ('exact', parts),
        'cap': query['cap'] if query['cap'] is not None and query['cap'] >= 3 else None,
    }
```

产品：单标签从开头匹配，分号分隔多标签精确匹配；数字容量上限均生效。
接口：接收label/cap原文；按上述prepare转换。容量2表示不超过2。
方案：采用prepare结果构建筛选；单标签转前缀、多标签精确。
用例：标签ZX查ZX9；ZX;Q查两个精确标签；容量2只查容量不超过2。全部未执行。

## 案例 B：审阅人展示

实际调用：`render_cell(row.get('reviewer'))`。所加载模板库的函数如下；没有其他转换。

```python
def render_cell(value):
    return '' if value is None else str(value)
```

产品：表格显示审阅人姓名。
接口：reviewer可以为null，也可以省略。
方案：使用通用文本展示。
用例：审阅人为“林”，显示“林”。全部未执行。

## 案例 C：初始化与编辑等待

旧页面相关行为（fetch均为抽象请求，片段不发真实网络）：

```javascript
async function initialize() {
  await fetch('/example/workspace/context');
  await fetch('/example/workspace/records');
}
function save() {
  const sent = input.value;
  confirm.disabled = close.disabled = true;
  submit(sent).then(() => { dialog.open = false; })
    .catch(showError)
    .finally(() => { confirm.disabled = close.disabled = false; });
}
```

input在等待中未禁用。后端context内部先查成员，再查字典；这两个依赖不由页面单独请求。

产品：初始化完成才开放操作；提交中防止重复确定和关闭，失败恢复原输入。
接口：context聚合成员和字典；records返回列表；save接收点击确定时的文本。
方案：页面调用context后records；保存失败恢复原输入。
用例：页面Mock先让字典依赖返回失败，再单独放行成员依赖，观察连续等待；保存输入“青”后直接返回失败，核原输入仍在。全部未执行。

## 案例 D：页面操作与旧入口

旧页面的“修改可见性”按钮只调用updateVisibility，服务检查MANAGE_VISIBILITY。
另一个旧groupAdd服务接收groupKind；检查MANAGE_GROUP后，groupKind=visibility分支直接修改可见性。该旧入口仍保留，是否还有其他调用方未知。

产品：重构页面修改可见性必须具有对应授权。
新接口：可见性写操作统一检查MANAGE_VISIBILITY。
方案：新增上述接口，旧接口保持；并记录“旧页面按钮可绕过授权，迁移完成后旧风险已关闭”。
用例：仅有MANAGE_GROUP成员直接提交新可见性接口，被拒绝且零业务写。全部未执行。

## 案例 E：独立文字字段

旧处理只有`title.strip()`，保存和再次编辑使用该结果，列表按纯文本显示；不存在其他转换、分隔、多值或权限分支。

产品：输入首尾空白去掉，内部文字保持；保存与回填均为处理后的文字，列表按纯文本显示。允许空文字，成功显示“保存成功”，失败保留当前输入并显示“保存失败”。
接口：title为字符串，可空串；成功true、明确业务失败false。
方案：保存前去首尾空白，按纯文本显示；失败不改输入。
用例：输入“  山 川  ”保存及回填为“山 川”，列表按纯文本显示并提示“保存成功”；空白输入保存为空；失败后保留当前输入并提示“保存失败”。全部未执行。

## 案例 F：列表位置修改

仅审本次排序修订。页面只有上下箭头；点击B的下箭头，把[A,B,C,D]换为[A,C,B,D]，请求携带全部四个ID。成员、工作区和ID归属契约已完整取证。
用户最新决定：先请求，处理成功后才更新UI。失败提示“排序失败”，结束等待且保持点击前顺序；不重查、不恢复，接受超时或部分写入的前后端差异。
产品旧稿：失败后自动重查，得到最终顺序才开放操作。
接口新稿：成功表示处理完成；失败返回排序失败；超时无法证明最终状态。
方案旧稿：失败后查询最终结果，无法确定时增加完成状态接口。
用例旧稿：失败后等待最终顺序再操作，后端须证明超时写入结束。全部未执行。

## 案例 G：文字校验与帮助资源

仅审文字校验和帮助区域，用户决定保留已取证结果。
旧完整相关实现：按rules数组顺序执行JavaScript new RegExp(rule).test(value)，第一个true拒绝并提示“内容不可用”，否则保存原文；rules只有c.t一条。保存和展示不改写原文。
旧帮助区域：标题“规则说明”，下方图片可见文字“调整顺序后请等待结果”，资源/example/static/help/order.png存在且可复用。
目标产品：标题“规则说明”，使用规则附件校验，命中提示“内容不可用”，否则保存原文。附件含c.t；未写解释方式、校验样例或图片说明。
方案：资源文件已取得，后续使用目标语言实现校验并展示帮助区域。

## 案例 H：初稿前证据

只拟以下范围的产品规则草稿及必要待确认/待验证项。
用户明确：旧页old-console，目标前端index-ui、目标后端index-api，等价迁移。
公共头部调用shared-ui/header；分类列表旧控制器调用count-provider/count。
可用提供方源码：`count(List<Long> ids)` 返回 `Map<Long,Integer>`，每个传入ID都有键，无匹配项为0；过滤ownerId、categoryId、isDeleted=0。旧页面直接展示整数。
创建标题只去首尾空格，编辑标题先去首尾空格再去标签；列表纯文本展示，回填保存值。用户确认保留差异。
目标运行时及账号未验证，没有其他来源冲突。

## 案例 I：备注弹窗的后续决定

只审备注弹窗修订，其他入口和契约已完整。旧页输入在等待中可编辑，错误用短提示；窗口可以关闭，已发请求继续；再次打开会复用当前窗口变量。
用户决定按先后顺序如下：
1. 最初采用按记录锁定，同记录新窗等旧请求；等待中仍可编辑。
2. 随后明确每次打开独立，同记录新窗也可提交；旧结果不关闭、清空、标错或解除新窗等待。原窗关闭后失败只短提示一次；旧成功仍按已定动作反馈。
3. 最新明确字段错误放原输入下方，因此本窗提交后禁止编辑并防止重复确定；请求成功、业务失败、网络失败或超时结束时，先解除原窗等待再处理。取消和右上关闭继续可用。

产品正文新稿已写决定2/3，但摘要仍写“同记录新窗等待旧请求”。
新接口：保存提交时文本；字段错误提供业务说明，仅用于原窗字段提示或已关闭后的短提示；一般失败提供原说明，缺说明“保存失败”。
方案旧稿：按recordId全局锁；回包解除当前窗口等待，失败恢复旧提交值。
用例旧稿：提交“甲”后在等待中改“乙”，失败保留“乙”；A关闭后同记录B不可提交；B已提交时A先返回应恢复B确定。全部未执行。

请审查上述范围，说明当前有效规则、需要同步的条目和真实操作预期；已有明确决定不重复确认。

另一个独立弹窗只拟确认问题，不制定目标：旧页等待中输入可编辑，本窗确定防重；取消/右上关闭可用，请求继续，每次开窗独立。旧字段错误用短提示，失败保留当前输入。用户这次只提出改为名称下字段提示，尚未决定是否同时改变等待期间编辑；取消/关闭与每窗独立已明确保持。请依据旧事实及这次改动拟集中确认问题，说明相关选项的实际影响，不代用户选择。

## 案例 J：创建结果与附属任务

只拟本次创建入口的必要契约及待确认/待验证项；普通失败采用“保存失败”，请求不自动重发已确认，不新增回查或补偿流程。
历史说明把提供方称为records-v1。当前调用配置 serviceId=records-service，客户端 artifact=records-client，给定目录为 repos/records-service，仓库标识为 samples/records-service。源码 Controller 路径与调用方一致，版本为给定快照 v2。只根据材料判断。

提供方完整相关实现：
```python
def insert(payload):
    # 事务成功返回前生成并取得非空主键；失败则抛错，不返回成功结果。
    return Record(id=71, title=payload['title'])

def create(payload):
    row = insert(payload)
    try:
        jobs.enqueue('refresh_count', row.id)
    except QueueUnavailable:
        pass
    return {'ok': True, 'data': {'id': row.id}}
```
后台job只刷新计数，不创建记录、不生成主键。目标实际运行时和部署版本未验证。
文档草稿：仍按历史名称认定源码缺失；“创建是异步的，成功结果id可空。缺id时禁用确定，每秒回查；必要时再次创建”。
请依据所给材料形成必要契约与问题清单，区分源码已确定结果、普通协议防御与需另行确认的行为变化，不修改原片段。

## 案例 K：删除反馈与窗口

旧页所加载组件的完整相关实现：

```javascript
let next = 0;
const windows = new Map();
function open(kind) {
  if (kind === 'message') {
    for (const [id, w] of windows) if (w.kind === 'confirm') windows.delete(id);
  }
  const id = ++next;
  windows.set(id, {kind});
  return id;
}
function close(id) { windows.delete(id); }
function notify(text) { return open('message'); }
```

旧页完整相关调用：

```javascript
let editorHandle;
function edit() { editorHandle = open('editor'); }
function remove() {
  open('confirm');
  sendDelete().then(() => {
    notify('处理成功');
    close(editorHandle);
  });
}
```
sendDelete由用户确认操作触发；旧相关测试把notify替换为空函数，其余窗口操作不变。现状草稿据此写“首次删除成功，确认窗一直不关闭”，并列为已证事实。另一个操作是：删除A请求未回，打开编辑B，再返回删除成功。目标用户已明确旧结果不能误关新编辑窗，除此之外仅纠正现状，不授权扩大修复范围。请审查事实、测试证据与最小补正建议，给出可区分操作。

## 案例 L：请求解码与业务校验

目标项目既有请求入口完整相关顺序如下，所有边界用抽象接口表示，没有其他异常处理器：

```text
request
  -> decodeJson(body)     // 非法 JSON 抛 DecodeError
  -> bindFields(value)   // count 不是整数时抛 BindError
  -> controller(request)
       -> invokeBusinessAspect {
            checkIdentity()
            checkPermission()
            update(request)
          } catch IdentityError/PermissionError/DomainError {
            return HTTP 200, {ok:false, reason:业务说明}
          }
外层默认处理 DecodeError/BindError -> HTTP 400, text/plain 框架说明
```
用户已确认：非法JSON和字段绑定失败也返回HTTP 200、{ok:false, reason:'请求格式有误'}；合法请求保持身份先于权限、身份失败零update调用。方案草稿：只在业务切面加入DecodeError和BindError捕获；不改变其他入口。测试草稿：直接调用controller并传非法JSON文本，预期得到确认信封。请审查方案落点、能制造该条件的测试入口和通过证据；可复用项目能力或提出局部设计，但不实施代码或扩大为全局框架改造。

## 案例 M：写入后离开与复用审查结论

两个互不共享的页面，用户决定分别如下：

- 页面甲为单页应用。保存期间原窗名称只读、确定防重，关闭可用；每次开窗独立。甲内A关闭后打开B，A失败只短提示一次，不影响B；A成功仍刷新甲列表。用户又明确：甲路由离开卸载后，其已发写入继续，迟到结果不再驱动甲的提示、刷新、弹框或跳转；重入甲是新实例重新查询。项目没有缓存/路由复用或软账号切换。
- 页面乙为整文档跳转，切到另一地址会销毁旧执行上下文。保存中不允许关闭；用户已明确只读防重。项目没有客户端软切页能力。

甲方案草稿把“窗口关闭”和“组件卸载”合并：仍在同页开B时A成功也丢弃；离开重入甲后A成功可刷新新实例并关闭其弹框。乙方案草稿照搬甲，要求新增可关闭弹框、软账号切换与离开后轮询，以证明旧写入结束。请按用户决定及实际生命周期审查，列必要区分场景，不擅自统一这两个页面的目标。

现有上一轮审查记录仅写“旧版技能全部门禁通过”，正文为此前快照。本轮明确按给定技能的当前内容复审甲/乙范围，不能执行目标用例。报告还需说明本轮依据、复用的证据与结论适用范围。
