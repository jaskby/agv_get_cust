# 公开网址小样本测试报告

测试日期：2026-08-12

## 测试范围

本次只使用不需要登录、验证码或付费账号的公开企业官网，每个站点只抓取首页，最大深度为 0，每个域名最多 1 个页面，请求间隔 2 秒。

使用的入口：

| 企业 | 公开入口 | 类型 |
|---|---|---|
| 南京大鹿智造科技有限公司 | https://www.wmswcs.com/zh | WMS/WCS 与仓储自动化 |
| 铂途AI | https://www.bootuai.com/ | WMS/WCS 与仓储执行平台 |
| 壹号智能 | https://www.ehointelligence.com/ | 穿梭车、密集存储与 WMS |
| 通天晓软件 | https://www.ittx.com.cn/ | WMS 与供应链软件 |
| 施格自动化 | https://sugarobot.com/ | 智能物流系统集成与 AGV |

入口配置文件：`seeds.public-sample.yaml`

## 实际采集结果

```text
采集页面：5
保存企业：5
失败：0
跳过链接：29
```

| 企业 | 系统评分 | 识别标签 | 公开联系信息 |
|---|---:|---|---|
| 南京大鹿智造科技有限公司 | 90 | AGV、MES、WCS、WMS、立体库、货架、输送线、家电、锂电 | guojx@deerwms.com |
| 施格自动化 | 60 | AGV、WCS、WMS、汽车、食品、医药 | info@seagullrobot.com |
| 铂途AI | 55 | AGV、MES、WCS、WMS | 首页未提取到公开联系方式 |
| 壹号智能 | 35 | WMS、仓储规划、食品 | changxinyu@ehointelligence.com |
| 通天晓软件 | 35 | WMS、食品、医药、家电 | 400 052 5566、mkt@ittx.com.cn |

以上信息来自对应公开首页，仍需人工打开来源页面核验；系统评分只反映关键词和公开证据，不代表真实合作意愿。

## 输出文件

- 数据库：`data/public-sample-v2.sqlite3`
- Excel：`exports/public-integrator-sample.xlsx`
- CSV：`exports/public-integrator-sample.csv`

## 适合后续接入的公开目录

以下入口可用于扩大企业发现范围，但需要开发“目录拆分适配器”，把名录中的企业名称、详情链接和企业官网拆成独立线索：

- 中国物流与采购联合会物流装备专业委员会：https://www.wlzb.org.cn/
- 亚洲物流双年展展商名录：https://www.tl-c.cn/exhibitor-directory
- 中国（广州）国际物流装备与技术展览会公开会刊/展商资料：https://www.chinalet.cn/
- 江西省物流与采购联合会会员名录：https://www.jiangxiwuliu.com.cn/

当前版本对企业官网可直接使用；对于展会和协会目录，暂时不要直接作为公司种子批量采集，以免把主办方页面错误识别成一家企业。
