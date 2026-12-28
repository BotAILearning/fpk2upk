# fpk2upk v1（工程骨架生成器）

把飞牛 fnOS 的 `.fpk` 按默认规则转换成绿联 UGOS 的 ugcli 工程骨架，
面向不怎么懂代码的用户：拖入 fpk，工具自动选路线、生成工程、写大白话报告。

## 用法

```bash
python3 fpk2upk.py <文件.fpk> [-o 输出目录] [--profile profile.json] [--route auto|native|docker]
cd <输出目录> && ugcli check && ugcli pack --build 1   # 生成 upk，需绿联开发者授权（一次性）
```

`profile.json` 一次性填好、以后复用：`author`、`privacy_policy_link`、
`license_agreement_link`、`source_code_link`、`technical_support_link`、`tag_type`。

## 默认规则

- 路线自动选：Docker 型或带运行时依赖走 Docker 仿真，其余走原生垫片。
- 原生垫片：`TRIM_*` 环境变量映射、etc/home/var/shares 目录布局、
  `Ugreen-User-*` 到 `X-Trim-*` 身份头翻译代理（剥掉外部伪造头）、
  生命周期脚本合并并跳过降权后执行不了的危险命令。
- 保守默认：root 或共享目录的应用 `only_admin: true`；
  权限按扫描结果声明，不无脑全开；原固定端口保留。
- 降级明说：fnos-cli、Docker socket、systemctl 等绿联无对应物的功能，
  在 `conversion-report.md` 里用大白话列出，不假装成功。

## 边界（v1 未验证）

- 只生成工程骨架，不生成已签名 upk；`ugcli check/pack` 需在有 ugcli 的机器跑。
- 垫片是 Python 脚本。UGOS Pro 基于 Debian 12，绿联开源合规仓
  （ugreen-opensource/ugospro-debian12）清单文档含 python3 / python3.11 包，
  系统层大概率有 python3；应用沙箱 PATH 未验证，启动脚本已做绝对路径兜底，
  仍需真机验证。
- Docker 路线需自己构建镜像并 `docker save` 成 tar 放进 `rootfs_<arch>/images/`。
- 二进制内写死的路径/字符串改不了；文本静态扫描的红项是下限。

## 桌面版（exe / dmg）

源码在 `desktop/`（Electron，中文界面）。用法：打开应用 → 把 `.fpk`
拖进窗口（或点选文件）→ 点「转换」→ 输出文件夹里得到 `.upk` 和
大白话转换报告，upk 在绿联应用中心手动安装。转换逻辑仍是单源的
`fpk2upk.py`，桌面版内置了独立 Python 运行时，用户不用装 Python。

- 第一次打包时，应用会从绿联官网
  （`osswaf.ugnas.com/pro/ugcli/download/`）下载对应平台的官方
  ugcli 1.1.0.31 到用户数据目录，约 20MB，只下一次；ugcli 不打进
  安装包分发。下载失败会大白话报错，检查网络后重试。
- build 号自动递增：同一应用同一版本每次转换 build +1，
  也会避开输出文件夹里已有的 upk build 号。
- Docker 路线的应用只生成工程，镜像需先构建成 tar 才能打包，
  应用里会明说。

### 未签名提示

安装包没有代码签名，第一次打开会被系统拦一下，这是正常的：

- Windows：SmartScreen 弹出时点「更多信息」→「仍要运行」。
- Mac：右键点应用 →「打开」→ 再点「打开」（双击会被 Gatekeeper 拦）。

### Windows 打包的执行位风险

绿联官方建议在 Linux 上用 `ugcli pack` 打包，因为 Windows 文件系统
不保留 Unix 执行位，包内脚本/二进制的执行权限可能不对，导致后端
起不来。桌面版在 Windows 上打包存在这个风险，转换出的 upk 请在
绿联真机上验证能正常启动；如起不来，改用 Mac/Linux 版或命令行在
Linux 上重新 pack。

### 构建

```bash
cd desktop
npm install
npm run build:win    # Windows exe（NSIS），产物在 ../dist/
npm run build:mac    # Mac dmg + zip（Apple Silicon），须在 Mac 上跑
npm run build:mac-x64  # Intel Mac
```

- Mac 一键脚本：`desktop/build-mac.sh`（Intel 传 `x64`），
  前置是装好 Node.js 20+。
- CI：`.github/workflows/build.yml`，windows + macos runner
  分别出 exe 和 dmg（手动触发或打 `v*` tag），产物未签名。
- dmg 只能在 macOS（本机 Mac 或 CI）上生成，Linux 上只能出 mac .app 的 zip。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

覆盖：原生垫片身份头翻译（含防伪造）、向导字段映射、Docker 路线生成。
另以栖Bot qibot-5.5.3-x86_64.fpk 实测生成骨架（`out/com.personal.qibot/`）。
