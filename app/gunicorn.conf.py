"""Gunicorn 单 worker 配置，后台线程只在 worker 初始化后启动一次。"""

workers = 1
threads = 4
bind = "0.0.0.0:18083"
accesslog = "-"
errorlog = "-"
capture_output = True


def post_worker_init(worker):
    worker.wsgi.extensions["worker"].start()
