# 本地开发

使用 Windows、Python 3.12 或 3.13。安装开发依赖后执行离线测试。

```powershell
python -m pip install -r requirements-dev.txt
python -X utf8 -m unittest discover -s tests
python -X utf8 tools/package.py
```

打包读取当前 Git 提交。先提交改动，并在独立的 DD 配置中验证安装、升级、停用、卸载和退出。提交前检查第三方声明和敏感数据。发布时更新清单与更新日志，推送与清单匹配的 v 版本标签会触发 GitHub Actions 创建稳定版 Release。普通分支推送只测试和构建。
