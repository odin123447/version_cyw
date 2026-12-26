from django.db import models

# Create your models here.
class History(models.Model):
    CONVERT_TYPE_CHOICES = [
        ('single', '单字转换'),
        ('text', '文本转换'),
    ]

    input = models.TextField(verbose_name="输入内容")
    # 输出存为列表：单字模式存多个候选，文本模式存单元素列表
    output = models.JSONField(default=list, verbose_name="输出内容")
    mode = models.CharField(max_length=10, default='s2t', verbose_name="转换方向")
    convert_type = models.CharField(max_length=10, default='text', choices=CONVERT_TYPE_CHOICES, verbose_name="转换类型")
    create_time = models.DateTimeField(auto_now_add=True, verbose_name="查询时间")
    session_key = models.CharField(max_length=40, null=True, blank=True, verbose_name="用户会话标识")

    class Meta:
        verbose_name = "简繁转换记录"