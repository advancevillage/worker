# 分步操作

以下从已安装技能的 `scripts/` 目录运行。命令中的书籍资源 ID、样本页码和路径应由实际文件确定，不能照搬历史样本。参数详情用各脚本 `--help`。

## 环境

Python 3.11+，依赖见 `scripts/requirements.txt`；Node.js 用于生成数学预览。macOS 需 Chrome 与 Xcode Command Line Tools（swiftc/Apple Vision）。不支持的系统不要直接运行 OCR 步骤。

```sh
TEXTBOOK_WORK="$HOME/Library/Caches/smartedu"
mkdir -p "$TEXTBOOK_WORK"
python3 -m venv "$TEXTBOOK_WORK/venv"
"$TEXTBOOK_WORK/venv/bin/python" -m pip install -r requirements.txt
PY="$TEXTBOOK_WORK/venv/bin/python"
```

已有合适虚拟环境可复用，不要求每次安装依赖。浏览器 profile 和 cookies 位于运行目录，不能进入交付包或日志。

## 1. 下载

```sh
"$PY" download_pdf.py --subject 数学 --grade 一年级 --version 人教版 \
  --volume 上册 --work-dir "$TEXTBOOK_WORK/download"
```

先查询实际目录候选；不确定的版本/年度须确认。下载器使用可见 Chrome，等待用户登录及 PDF.js 阅读器加载，再调用阅读器 getData 获取完整 PDF。不能把动画 PNG 或网页请求当作教材下载。生成 books.json，各资源目录有 download.json/source.pdf。下载后校验 PDF 可打开、页数和哈希。

可用 `--browser-profile PATH` 复用已有独立登录；用户明确授权导入 Cookie 时使用 `--cookies-file PATH`（仅本人可读的 Cookie JSON），不把 token 写在命令行或技能内。登录等待超时后保留状态，用户登录完成再重跑。

## 2. PNG 与页码

从 books.json 取得单册绝对路径，记为 TEXTBOOK_BOOK。使用暂存归档承接命名图片，最终输出另建目录。

```sh
"$PY" render_pdf.py --book-dir "$TEXTBOOK_BOOK" --dpi 300 --format png
"$PY" identify_pages.py --book-dir "$TEXTBOOK_BOOK"
```

检查 mapping.json 和 review.html。分类允许封面、序言、目录、正文、后记、版权页、封底、空白页。异常需查看对应页后修正 category/printed_page/issues 并确认 reviewed；不能机械清空问题列表。正文页码由印刷数字确定，不按 PDF 序号或固定偏移猜测。重复页码等不能通过 reviewed 绕过。

```sh
"$PY" organize_book.py --book-dir "$TEXTBOOK_BOOK" --output "$TEXTBOOK_WORK/archive"
```

archive.json 指向命名图片目录，如 image/封面-01.png、image/24.png。这是处理中间目录，最终扁平目录采用 pid。

## 3. 本地压缩与兜底

安装本地命令行工具一次：`brew install pngquant oxipng`。输入是归档后的 PNG。整书省略 `--files`，多册省略 `--book-dir` 并使用工作目录的 books.json。

```sh
"$PY" compress_images.py --work-dir "$TEXTBOOK_WORK/download" --book-dir "$TEXTBOOK_BOOK" --files 封面-01.png 24.png
```

脚本逐页从原图生成 oxipng 无损候选和三个 pngquant 调色板候选；符合色差、边缘及局部误差门槛者按字节数择小，保留原图作为候选。具体参数在 local_png.py。带透明或色彩配置的特殊输入优先走无损路径。样本验收时以原尺寸看声调、浅灰笔画、格线和插图渐变。

再次运行同一命令即可续跑；`--action status` 查看各册已归档数量。local-compression/ 保存原图、最终图和回执。已有完整 TinyPNG 页沿用既有字节和 pid；部分网站轮次保留，待处理页从原图本地编码。

本地依赖不可用或需要网站兜底时，在本次任务已授权上传的范围内显式选择 `--backend tinypng`，可用 `--files` 限定失败页。网站默认两轮，第二轮上传第一轮的下载结果。旧任务沿用原目标，需显式变更时使用 `--action set-rounds --rounds N`。限流、验证码或未观察到上传即暂停；解除后以同一后端执行 `--action resume` 再运行。流水线入口使用 `--compression-backend tinypng` 选择兜底。

## 4. 点读样本与整书

```sh
"$PY" flat_pipeline.py --book-dir "$TEXTBOOK_BOOK" \
  --output "$TEXTBOOK_WORK/sample-output" --work-dir "$TEXTBOOK_WORK/flat-work" \
  --images 封面-01.png 24.png --review-dir "$TEXTBOOK_WORK/reviews"
```

review-dir 中为 `{源文件名去后缀}.review.json`，格式见协议参考。缺少审核文件会生成 OCR 草稿并 tell-me；查看原图补全插画、多边形、文本与公式，确认后重跑。自动识别不是完整语义分割。

英文区域需同时包含原文和中文译文，还必须生成关联中文译文图才能完成校验。当前 flat_pipeline 不自动串联翻译：英文流程使用 build_book_index.py → extract_flat.py → translate_content.py（需要时）→ render_translation.py → validate_book.py 分步完成，分别读 `--help`。候选索引在工作目录 candidate-book.json，逐页任务在 jobs.json。

全书省略 --images，必须保证每页通过校验；完整输出包含教材.pdf。--output 指向最终册目录，--work-dir 与输出互不包含且位于同一文件系统（发布采用 rename）。不得与仍在压缩的命名归档重叠。

## 5. 校验与发布

`validate_book.py --root OUTPUT` 验证索引、pid/真实格式/尺寸、每页区域、资源引用和翻译图，并生成预览。候选索引用 `--candidate PATH`，全部通过后才发布 content/book.json。

打开 content/preview/<pid>.html：检查左图适合窗口、右侧 pid/尺寸、每区域坐标直接展示、插画和公式排版、边界点击对应卡片、正文页码跳转。使用正常桌面窗口（如1440×900），截图不截成超长整页。逐页审核文本与轮廓，检查页码未混入点读内容。

flat_pipeline 会保留替换输出的备份和发布日志。只更新已有整书的样本时，应先备份旧 image/content，再有选择地合并文件与 book.json 的对应条目；不得用只含样本的索引丢弃其他页。单纯发布两页样本需明确标为样本。

## 迁移与预览

重新从 PDF 生成 PNG 后，再完成压缩，使用：

```sh
"$PY" migrate_page.py --old OLD_PAGE_JSON --image NEW_PNG --output NEW_REVIEW_JSON
```

迁移按实际宽高缩放多边形，更新图片资产和哈希，产出 reviewed=false。叠图核对后确认，重建索引/内容/预览；不能直接改旧 pid 后缀。旧无后缀 JPEG pid 仅保留读取兼容，新输出必须带后缀。

预览模板在 preview_content.py；tools/render_math.cjs 使用随包 KaTeX 0.16.22 输出 MathML，打开 HTML 无需 CDN。图片左侧适合窗口、可缩放；右侧区域独立滚动，坐标常显，插画预览限高200px。

## 高级轮廓工具

具体选择规则见[轮廓与视觉验收](contour-quality.md)。独立底板可用 refine_background.py；收缩范围使用 --mode replace 和哈希绑定的 protected 证据。contour_review.py 用于曲线细分、诊断和前后叠图；merge_areas.py 的 --connected-container-confirmed 用于已核对连通的教学容器。气泡仅圈实际内容。工具生成的候选均需复核，再构建内容与预览。
