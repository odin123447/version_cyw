"""Gunicorn 生产启动配置。

用法（Linux）：
    gunicorn webapp_2.wsgi:application -c deploy/gunicorn.conf.py
"""
import multiprocessing

bind = '0.0.0.0:8000'
workers = multiprocessing.cpu_count() * 2 + 1
threads = 2

# 导出 Word 是同步任务，字体渲染耗时较长，超时时间给足
timeout = 300
graceful_timeout = 30
keepalive = 5

accesslog = '-'
errorlog = '-'
loglevel = 'info'
