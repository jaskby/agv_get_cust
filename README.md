# 全国物流自动化集成商获客 Agent

这是一个本地单用户工具，帮助 AGV/无人叉车销售人员从公开企业官网和公开名录中整理物流自动化集成商线索。

## 边界

只采集公开企业页面和企业公开业务联系方式，不登录、不绕过验证码、不使用代理池、不抓取私人微信/手机号、不自动发送短信、邮件或社交平台消息。所有线索都需要人工核验。

## 安装

```bash
cd integrator_lead_agent
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[test]'
cp seeds.example.yaml seeds.yaml
```

如果当前环境暂时没有网络或依赖安装权限，核心模块仍可运行；Streamlit 和完整网页解析依赖安装成功后再启动界面。

## 使用

初始化数据库：

```bash
python -m lead_agent.cli init-db --db data/leads.sqlite3
```

查询本地线索：

```bash
python -m lead_agent.cli search --db data/leads.sqlite3 --query "华东 AGV/AMR 集成商" --limit 50
```

采集配置的公开网址：

```bash
python -m lead_agent.cli crawl --db data/leads.sqlite3 --seeds seeds.yaml --query "全国做 WMS/WCS 和立体库的系统集成商，优先 70 分以上"
```

启动中文界面：

```bash
streamlit run app.py
```

可以输入：

> 找全国做 WMS、WCS、立体库的系统集成商，排除已经有无人叉车产品的公司，优先汽车和锂电行业，评分 70 分以上。

第一版是“种子网址驱动”，不会自动覆盖全网。建议先用少量公开网址验证数据质量，再逐步加入全国协会、展会和企业目录入口。
