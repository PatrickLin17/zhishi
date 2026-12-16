# 织时的第三方软件与产品参考

[项目权利声明](LICENSE)仅适用于原创部分。第三方软件及其内含组件由各自权利人授权。感谢下列项目的维护者和贡献者。

## 实际使用的软件

下面的版本来自本次 Windows x64 验证构建。前端由 [npm 锁文件](package-lock.json)确定，Python 的[安装要求](requirements.txt)允许部分版本浮动。具体下载包以该次构建随附的文件为准。

| 用途 | 组件及版本 | 许可与原文 |
| --- | --- | --- |
| 自动排班 | [Google OR-Tools](https://github.com/google/or-tools/tree/v9.12) 9.12.4544，通过 [CP-SAT 入口](src/local_scheduler/solver/ortools_runtime.py) 调用 | Copyright 2010–2025 Google LLC，Apache-2.0。[许可、内含计算库和对应源码入口](docs/licenses/ortools-9.12.4544.txt) |
| 桌面窗口 | [Electron](https://github.com/electron/electron/tree/v39.8.10) 39.8.10 | [Electron 的 MIT 许可及相关源码入口](docs/licenses/electron-39.8.10.txt)。Chromium、Node.js、FFmpeg 等另有各自的条款，见对应发行包的 `LICENSES.chromium.html` |
| 界面、图标和动画 | [React 与 React DOM](https://github.com/facebook/react) 19.2.7、[Ant Design](https://github.com/ant-design/ant-design) 6.6.8、[Phosphor](https://github.com/phosphor-icons/react) 2.1.10、[Motion](https://github.com/motiondivision/motion) 12.40.0、[Tailwind CSS](https://github.com/tailwindlabs/tailwindcss) 3.4.19 | [前端包逐项版权和 MIT 许可](docs/licenses/renderer.txt)，另保留 [Ant Design SVG 图标](public/licenses/@ant-design-icons-svg@4.6.0.txt)和 [modern-normalize](public/licenses/modern-normalize.txt) 的声明 |
| 表格与数据 | [pandas](https://github.com/pandas-dev/pandas) 2.3.3、[NumPy](https://github.com/numpy/numpy) 1.26.4、[openpyxl](https://pypi.org/project/openpyxl/) 3.1.5、[xlrd](https://github.com/python-excel/xlrd) 2.0.2、[Protobuf](https://github.com/protocolbuffers/protobuf) 5.29.6 | 主要为 BSD、MIT。xlrd 含两份声明，NumPy 随附 OpenBLAS 等独立条款，详见 [Python 原文汇总](docs/licenses/python.txt) |
| 本地服务与测试 | [FastAPI](https://github.com/fastapi/fastapi) 0.168.1、[Uvicorn](https://github.com/Kludex/uvicorn) 0.58.0、[HTTPX2](https://github.com/pydantic/httpx2) 2.18.1 | MIT、BSD-3-Clause。见 [Python 原文汇总](docs/licenses/python.txt)，含间接依赖 |
| 运行环境 | [CPython](https://www.python.org/) 3.12.10、[SQLite](https://www.sqlite.org/copyright.html) 3.49.1 | [解释器及随附声明](docs/licenses/python.txt)。SQLite 核心为公有领域 |

[Python 原文汇总](docs/licenses/python.txt)按项目声明的依赖及其所需的其他包收集，另附可能进入成品的打包辅助库声明。收录某个包不代表其全部代码都进入了客户端。OR-Tools 的 Python 接口和内含的 C++ 库分别列出，后者包括 COIN-OR 和 Eigen 的许可、版本及上游补丁入口。

### 开发与构建

开发环境还使用 Vite、TypeScript、PostCSS、Autoprefixer、concurrently、wait-on、React 插件和类型声明，版本及许可标识见 [package-lock.json](package-lock.json)。[Windows 构建依赖](requirements-build.txt)包括 [PyInstaller 及其打包例外](https://pyinstaller.org/en/stable/license.html) 和生成测试表格的 [xlwt](https://pypi.org/project/xlwt/1.3.0/)。[手动测试表格脚本](scripts/build_manual_schedule_test_package.mjs)另引用外部工具 `@oai/artifact-tool`，仓库不提供该工具或其授权。

## 产品设计参考与致谢

以下项目用于排班产品调研。查阅过项目文档、界面或源码，并不意味着随本项目分发了它们的实现。下表记录参考方向，未将这些项目作为运行依赖。链接指向所核对的版本。

| 项目 | 参考的产品问题 | 上游许可 |
| --- | --- | --- |
| [pyworkforce](https://github.com/rodrigo-arenas/pyworkforce/tree/ca489250) | 人力情景测算、多技能覆盖、班中休息 | [MIT](https://github.com/rodrigo-arenas/pyworkforce/blob/ca489250/LICENSE) |
| [nurse-scheduling](https://github.com/j3soon/nurse-scheduling/tree/4ab3f119) | 跨周期班序、人员资质、需求矩阵 | [AGPL-3.0](https://github.com/j3soon/nurse-scheduling/blob/4ab3f119/LICENSE) |
| [Schichtplaner](https://github.com/lennystepn-hue/schichtplaner/tree/91a91bb) | 班表视图、首页概览、导航 | [MIT](https://github.com/lennystepn-hue/schichtplaner/blob/91a91bb/LICENSE) |
| [Frappe HR](https://github.com/frappe/hrms/tree/def07e91) | 月度班表、拖动调班和员工申请 | [GPL-3.0](https://github.com/frappe/hrms/blob/def07e91/license.txt) |
| [Timefold Employee Scheduling](https://github.com/TimefoldAI/timefold-quickstarts/tree/7f947ba3/use-cases/employee-scheduling) | 班次约束、偏好、公平和未分配班次 | [Apache-2.0](https://github.com/TimefoldAI/timefold-quickstarts/blob/7f947ba3/LICENSE.txt) |
| [shift_schedule](https://github.com/weiran-aitech/shift_schedule/tree/740cf2c5) | 临时调整时减少变动、跨期衔接和人员搭配 | 所核版本未找到明确的代码许可，不据此复制或分发代码 |

## 在 Windows 成品中查找许可

- 根目录的 `PROJECT-LICENSE.txt` 是本项目的权利声明。根目录的 `LICENSE` 属于 Electron，`LICENSES.chromium.html` 含其内置组件的声明。
- `licenses/python.txt`、`licenses/ortools.txt`、`licenses/electron.txt` 提供本次构建的许可及相关源码入口。
- `resources/app/app-dist/THIRD_PARTY_NOTICES.txt` 与同级 `licenses/` 提供界面组件声明。

以上布局适用于从本仓库构建的客户端。维护者请按[构建与发布检查](docs/ARCHITECTURE.md#验收)核实实际分发文件和相应源码。
