# Zemiok 壁纸轮换工具

[英文](./README-EN.md)



一个 Windows 桌面壁纸自动切换小工具：**本地文件夹轮换 + 随机/顺序切换 + 收藏夹 + 历史记录 + 系统托盘**。
纯 Python 实现，只用标准库（`tkinter` / `ctypes` / `winreg`）就能跑，不需要 pywin32、不需要 pystray。

```
┌──────────────────────────────────────────────────────────────┐
│ 立即换一张  暂停轮换  上一张  收藏当前 │ 重新扫描  打开文件夹 │
├──────────────────────────────────────────────────────────────┤
│ 图库 │ 轮换设置 │ 收藏夹 │ 历史记录 │ 关于                   │
│                                                              │
│  来源文件夹列表        ┌─ 预览 ─┐    搜索框 + 图片列表        │
│  D:\壁纸\风景 (32 张)  │ 缩略图 │    日出.jpg   2.3 MB        │
│  D:\壁纸\动漫 (18 张)  └────────┘    星空.png   1.1 MB        │
├──────────────────────────────────────────────────────────────┤
│ 轮换中 · 下次 12:34 · 图片 50 张          当前：日出.jpg      │
└──────────────────────────────────────────────────────────────┘
```

---

## 一、快速开始

### 1. 直接运行（源码方式）

```bat
:: 双击这个文件即可（后台静默启动，无黑窗口）
启动壁纸工具.vbs

:: 或者双击（会先弹出一个控制台窗口，方便看报错）
启动.bat
```

也可以在命令行里运行：

```powershell
python main.pyw                                  # 打开图形界面
python main.pyw --minimized                      # 直接最小化到系统托盘
python main.pyw --next                           # 只换一张，不开界面（可做计划任务）
python main.pyw --install-startup                # 命令行方式安装开机自启
python main.pyw --remove-startup                 # 取消开机自启
python main.pyw --version                        # 查看版本
python selftest.py                               # 自检：检查各模块是否正常
```

要求：Windows 10 / 11，Python 3.9 或更高版本（安装 Python 时请勾选 **tcl/tk** 和 **Add Python to PATH**）。

### 2. 可选依赖 Pillow

不装 Pillow 也能正常换壁纸（支持 jpg / jpeg / bmp / png / gif / tif）。
装了以后还能得到：**缩略图预览**、**WebP / AVIF / HEIC 等格式自动转换**、**自动显示图片尺寸**。
MP4 视频可作为轮换壁纸，但需要另外安装 [MPV](https://mpv.io/)；MPV 可执行文件可添加到系统 PATH，或在“关于”页指定 `mpv.exe`。切换时会淡出至黑场再淡入下一张。

```bat
python -m pip install -r requirements.txt
:: 或者
python -m pip install Pillow
```

### 3. 打包成单个 exe（可选）

```bat
build_exe.bat
```

产物在 `dist\Zemiok.exe`。如果想让数据跟着 exe 走（绿色便携版），
在 exe 同目录新建一个名为 `portable` 的空文件即可。

---

## 二、文件结构

```
Zemiok\
├─ main.pyw                 程序入口（.pyw 用 pythonw 运行时不会出现控制台）
├─ selftest.py              自检脚本（不修改壁纸，只做检查）
├─ 启动壁纸工具.vbs          静默启动（推荐双击这个）
├─ 启动.bat                 带控制台的启动方式（排查问题用）
├─ build_exe.bat            PyInstaller 打包脚本
├─ requirements.txt         可选依赖（Pillow）
├─ README.md                本文件
└─ zemiok\
   ├─ __init__.py           版本与应用名
   ├─ paths.py              数据目录、默认“图片”文件夹定位
   ├─ config.py             配置 / 历史 / 收藏的 JSON 读写
   ├─ imageutil.py          图片/视频扫描、缩略图、BMP 转换（Pillow 可选）
   ├─ video.py              MPV 视频壁纸与淡出/淡入过渡
   ├─ winapi.py             SystemParametersInfo 壁纸接口、开机自启、
   │                        气泡通知、纯 ctypes 系统托盘、程序图标生成
   ├─ engine.py             轮换引擎（抽牌、定时器、历史、暂停恢复）
   └─ gui.py                tkinter 图形界面
```

数据目录（默认 `%APPDATA%\Zemiok`）：

| 文件 | 作用 |
| --- | --- |
| `config.json` | 全部设置 |
| `history.json` | 播放历史（默认保留 500 条） |
| `favorites.json` | 收藏夹 |
| `state.json` | 上次用的壁纸等运行状态 |
| `thumbs\` | 缩略图缓存 + 非原生格式转换出的 BMP |
| `logs\zemiok.log` | 运行日志 |

> 如果程序目录下存在 `portable` 文件或 `data` 目录，数据会改用程序目录内的 `data\`，实现绿色便携。

---

## 三、界面说明

### 图库
- **添加文件夹…**：选择一个装壁纸图片的文件夹；可以添加多个，工具会在这些文件夹之间轮换。
- **包含子文件夹**：勾选后会递归扫描（例如按 `风景\2024\` 这种层级存放时很有用）。
- **使用系统图片文件夹**：一键把 `C:\Users\<你>\Pictures` 加进来。
- 中间是图片列表：支持**搜索**、双击或回车**直接设为壁纸**、右键可收藏 / 打开位置 / 复制路径。
- 右侧是选中图片的预览与信息。

### 轮换设置
- **切换间隔**：单位分钟，允许 0.05（3 秒）～1440（1 天）；右侧有快捷按钮。
- **切换顺序**：`随机`（打乱牌堆，每张都轮过一遍才重洗）或 `按文件名顺序`。
- **填充方式**：填充 / 适应 / 拉伸 / 跨屏 / 居中 / 平铺，对应 Windows 的桌面背景设置。
- **尽量避免重复**：保证刚换过的那张不会紧接着又出现。
- **每次切换后弹出通知**：切换后在托盘弹出气泡提示。
- **MP4 视频轮换**：MP4 与图片共同参与随机/顺序轮换；需安装 MPV。视频会循环播放，切换时淡出至黑场再淡入下一张。

### 收藏夹
收藏的图片会被**优先纳入轮换范围**（即使它不在任何来源文件夹里）。
双击卡片即可设为壁纸，右键可取消收藏 / 打开位置 / 复制路径。

### 历史记录
记录每次切换的时间、文件、触发方式和填充方式；可以**重新应用**某一条、
把某条**加入收藏**，或者清空历史。

### 关于
开机自启、启动后最小化、启动后自动轮换等开关，以及数据/配置/日志的快捷入口。

---

## 四、系统托盘

关闭窗口（点右上角 ×）**不会退出程序**，而是隐藏到系统托盘继续轮换。

托盘图标右键菜单：

```
打开主界面
立即换一张
暂停/继续轮换     ← 暂停时显示勾选
──────────────
收藏当前壁纸
打开当前壁纸所在文件夹
──────────────
退出
```

双击托盘图标 = 打开主界面。想彻底退出请用托盘菜单里的“退出”，或者按 `Ctrl+Q`。

---

## 五、快捷键

| 快捷键 | 功能 |
| --- | --- |
| `Ctrl+N` | 立即换一张 |
| `Ctrl+B` | 回到上一张（按历史回放） |
| `空格` | 暂停 / 继续轮换 |
| `F5` | 重新扫描文件夹 |
| `Ctrl+Q` | 退出程序 |
| `Delete` | 在图库页移除选中的来源文件夹 |

另外：**检测到全屏程序（游戏、全屏视频）时会自动暂停轮换**，退出全屏后自动恢复。

---

## 六、配置项（config.json）

```jsonc
{
  "folders": ["D:\\壁纸\\风景", "C:\\Users\\me\\Pictures"],  // 来源文件夹
  "recursive": false,            // 是否包含子文件夹
  "interval_minutes": 30,        // 切换间隔（分钟）
  "mode": "random",              // random=随机，sequential=按文件名顺序
  "style": "fill",               // fill/fit/stretch/span/center/tile
  "mpv_path": "",                // MPV 可执行文件路径；留空时从 PATH 自动查找
  "autostart": false,            // 是否已开启开机自启
  "start_minimized": false,      // 启动后直接最小化到托盘
  "auto_start_rotation": true,   // 启动后自动开始轮换
  "avoid_repeat": true,          // 尽量避免重复
  "shuffle_round": true,         // 顺序模式下每轮重新打乱起点
  "history_limit": 500,          // 历史保留条数
  "notify": false,               // 每次切换后弹通知
  "window_geometry": "1040x680+120+80",
  "last_folder": "D:\\壁纸"
}
```

改完保存后按 `F5`，或者在“关于”页点“打开配置文件”后重启程序生效。

---

## 七、开机自启的两种方式

1. **界面里勾选**：`关于` → `开机自动启动（写入当前用户启动项）`。
2. **命令行**：`python main.pyw --install-startup`。

两者都是往注册表 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`
写入一个名为 `Zemiok.Wallpaper` 的字符串值，内容是
`"<pythonw.exe 或 Zemiok.exe>" "<main.pyw>" --minimized`。
取消自启只需把勾去掉，或运行 `python main.pyw --remove-startup`。

---

## 八、常见问题

**Q：切换后桌面没变化？**
1. 先看窗口底部状态栏有没有出现红色/⚠ 提示；
2. 打开 `%APPDATA%\Zemiok\logs\zemiok.log` 看具体报错；
3. 部分“动态壁纸”类软件（Wallpaper Engine 等）会接管桌面，需要先关掉它们；
4. 如果系统装了第三方桌面/壁纸美化工具，`SystemParametersInfo` 可能被拦截。

**Q：图片列表是空的？**
说明来源文件夹里没有识别到图片或视频。检查：文件夹路径是否正确、是否勾选了“包含子文件夹”、
扩展名是否在支持范围内（jpg/jpeg/bmp/png/gif/tif/webp/avif/heic/mp4…）。

**Q：预览显示“无预览”？**
没有安装 Pillow。执行 `python -m pip install Pillow` 后重启程序。

**Q：想看 WebP / HEIC 壁纸？**
需要 Pillow（HEIC 还需要系统安装 HEIF 图像扩展）。程序会自动转成 BMP 缓存后再设置。

**Q：MP4 视频没有开始播放？**
请安装 MPV，并在“关于”页选择 `mpv.exe`，或将 MPV 添加到系统 PATH。MP4 视频会在桌面图标后循环播放。

**Q：怎么临时不让它换？**
按 `空格` 或点工具栏的“暂停轮换”，也可以从托盘菜单暂停。

**Q：想彻底退出？**
托盘图标右键 → 退出，或窗口里按 `Ctrl+Q`。直接关窗口只是隐藏。

---

## 九、实现要点（给想看代码的人）

- **设置壁纸**：`user32.SystemParametersInfoW(SPI_SETDESKWALLPAPER, 0, path, SPIF_UPDATEINIFILE | SPIF_SENDCHANGE)`；
  同时把 `HKCU\Control Panel\Desktop` 的 `WallpaperStyle` / `TileWallpaper` 写成所选填充方式。
  先用原图尝试，失败才转成 24 位 BMP 重试（BMP 是唯一被保证支持的格式）。
- **系统托盘**：只用 ctypes 调用 `Shell_NotifyIconW`，在一个后台线程里创建
  `HWND_MESSAGE` 隐藏窗口并跑 `GetMessage` 循环；菜单命令通过回调丢进
  `queue.Queue`，由 tkinter 主线程每 200ms 取出来执行，避免跨线程操作控件。
- **程序图标**：不附带二进制资源，首次运行用纯 Python（`zlib` + `struct`）
  画一张 64×64 的 RGBA 图并编码成 PNG-in-ICO，写到数据目录里使用。
- **轮换引擎**：用“牌堆（deck）”模型实现随机与顺序两种模式——
  牌堆抽空后重洗，随机模式下保证一轮内不重复；`threading.Condition`
  每秒检查一次是否到点，暂停/改间隔能立即生效。
- **视频壁纸**：MPV 嵌入 Windows 桌面壁纸层播放 MP4；切换时通过桌面层上的透明黑幕淡出/淡入，不影响桌面图标。

---

## 十、许可

MIT

## 十一、Star History
## Star History

<a href="https://www.star-history.com/?repos=Zhischooler%2FZemiok&type=date&legend=bottom-right">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/chart?repos=Zhischooler/Zemiok&type=date&theme=dark&legend=bottom-right" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/chart?repos=Zhischooler/Zemiok&type=date&legend=bottom-right" />
   <img alt="Star History Chart" src="https://api.star-history.com/chart?repos=Zhischooler/Zemiok&type=date&legend=bottom-right" />
 </picture>
</a>