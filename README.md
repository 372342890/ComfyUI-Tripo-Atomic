# Tripo3D Atomic 自定义节点

可作为 Git 仓库根目录发布的 ComfyUI / ByteArtist 插件。直接调用
[Atomic Tripo3D 1.0.0](https://3d.bytedance.net/docs/atomic-api.html#/cap/tripo3d-model-gen-1-0-0)，
不使用 AI Studio CLI。

## 安装

[下载插件源码 ZIP](https://github.com/372342890/ComfyUI-Tripo-Atomic/archive/refs/heads/main.zip)，
将解压后的插件目录放入 `ComfyUI/custom_nodes/ba-original-model-chain/`，
使用运行 ComfyUI 的 Python 安装 `requirements.txt`，再重启 ComfyUI。
也可以将 Git 仓库克隆到同一路径；已有同名插件时先备份再更新，不要安装两个副本。

Git 安装地址：`https://github.com/372342890/ComfyUI-Tripo-Atomic.git`。

ByteArtist 使用房间支持的自定义节点 Git 安装入口填写上述地址；安装后重启房间，并点击
工作台底部「刷新」更新节点目录。通过 Git 分发插件与登记到 ComfyUI Manager
公共列表是两件事，本包没有声称已登记公共列表。

## 使用

搜索 `Tripo3D 图生模型 · Atomic 1.0.0`，节点类型为
`TripoAtomic3DGenerate`。连接一张 `IMAGE`，填写 Atomic 租户 Key，
或由服务端设置 `AI_STUDIO_ATOMIC_TENANT_KEY`。账号 Cookie 不能代替租户 Key。

默认契约为 `tripo3d.model_gen / 1.0.0`，模型为 `v3.1-20260211`。
输出为本地 GLB 路径和 GLB 下载地址；可以接入已有模型审核与 36 帧旋转链路。
插件保留 `Douyin3DGenerate` 旧类型兼容、面数文本转换、模型审核和原版旋转节点。
完整五路工作流还需要原工作台已有的其他生图、文本与 WebP 保存节点。

`texture_size` 是下载后内嵌固有色验收规格，不是 Atomic 生图参数。
任务回执可在网络中断后恢复，只有明确成功的任务才下载模型。
不要将租户 Key、Cookie、任务回执或输出模型提交到 Git。

## 验证状态

接口与任务处理的 14 项本地测试已通过。当前工作台已安装模型节点并完成
五路参数编辑与目录刷新核对。尚未配置 Atomic 租户 Key，真实模型生成、
模型外观与旋转播放尚未验收。

仓库内容为可安装的插件源码；完整五路工作流包单独提供。
