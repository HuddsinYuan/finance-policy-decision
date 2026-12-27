# HomeFinance

本机运行的中文家庭投资工作台。将公开市场、财务核对、投资研究和决策记录分别管理。没有券商交易权限。

- [家庭投资工作手册](docs/家庭投资工作手册.md)规定现金、目标、集中度和复盘顺序。
- [模型验证](docs/模型验证.md)说明每周实验、基准和升级条件。
- [市场数据核对](docs/TradingView.md)说明接口、观察范围和数据修订。
- [资料库](reference/README.md)整理投资方法、应用边界与原始出处。
- [部署与隐私](docs/来源与部署.md)说明来源、运行条件和密钥管理。

## 本机运行

适用于 macOS。使用 Python 3.14 创建 .venv 并按 requirements.txt 安装依赖。在该环境执行 storage.py 初始化本机密钥，再配置独立的只读 Beancount 输入和产品清单。用 model.py 导入市场周线后执行 routine.py，最后执行 install.py 注册本机服务。访问 http://127.0.0.1:8787/ 查看总览，执行 unlock.py 打开家庭视图。运行 setup_social.py 可选择授权 X 的只读数据源。

公开分支不含私有输入、账户映射、金融行情缓存、机器配置、令牌或家庭决策。新副本需要自己的数据，不能用公开代码恢复家庭账目。测试使用独立临时目录，命令为 `.venv/bin/python -B -m unittest discover -s tests -v`。
