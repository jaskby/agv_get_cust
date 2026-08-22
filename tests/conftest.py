import pytest


@pytest.fixture
def sample_html():
    return """
    <!doctype html>
    <html lang="zh-CN">
      <head><title>华智智能物流系统有限公司</title></head>
      <body>
        <header><h1>华智智能物流系统有限公司</h1></header>
        <main>
          <p>我们是仓储自动化系统集成商，提供 AGV、WMS、WCS、立体库与输送线解决方案。</p>
          <p>服务汽车、锂电、家电制造客户，拥有汽车工厂托盘搬运项目案例。</p>
          <a href="/about">关于我们</a>
          <a href="/cases">项目案例</a>
          <a href="/contact">联系我们</a>
          <a href="https://outside.example/">外部链接</a>
          <a href="/manual.pdf">下载资料</a>
        </main>
        <footer>
          <a href="tel:021-12345678">021-12345678</a>
          <a href="mailto:info@huazhi.example">info@huazhi.example</a>
        </footer>
      </body>
    </html>
    """
