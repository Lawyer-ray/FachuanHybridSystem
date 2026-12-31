import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('agent', '0039_agent_mcp_server'),
        ('cases', '0048_upper_search_trgm'),
        ('contracts', '0058_merge_20261219_2100'),
        ('message_hub', '0029_inboxmessage_urgency_tag_and_more'),
        ('organization', '0012_lawfirm_name_unique'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='IntakeDraft',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('source_key', models.CharField(max_length=160, unique=True, verbose_name='幂等键')),
                ('status', models.CharField(choices=[('draft', '草稿'), ('analyzing', '分析中'), ('ready', '待确认'), ('committed', '已建项'), ('discarded', '已丢弃'), ('failed', '失败')], db_index=True, default='draft', max_length=16, verbose_name='状态')),
                ('instruction_text', models.TextField(blank=True, default='', verbose_name='律师指令原文')),
                ('draft', models.JSONField(blank=True, default=dict, verbose_name='草稿内容')),
                ('provenance', models.JSONField(blank=True, default=dict, verbose_name='字段级来源')),
                ('warnings', models.JSONField(blank=True, default=list, verbose_name='提示与告警')),
                ('needs_review', models.JSONField(blank=True, default=list, verbose_name='待复核字段')),
                ('model', models.CharField(blank=True, default='', max_length=120, verbose_name='抽取模型')),
                ('analyzed_at', models.DateTimeField(blank=True, null=True, verbose_name='分析完成时间')),
                ('committed_at', models.DateTimeField(blank=True, null=True, verbose_name='提交时间')),
                ('commit_result', models.JSONField(blank=True, default=dict, verbose_name='提交结果')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='创建时间')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='更新时间')),
                ('agent_session', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='intake_drafts', to='agent.agentsession', verbose_name='来源 Agent 会话')),
                ('case', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='source_intake_drafts', to='cases.case', verbose_name='生成的案件')),
                ('committed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='intake_drafts_committed', to=settings.AUTH_USER_MODEL, verbose_name='提交人')),
                ('contract', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='source_intake_drafts', to='contracts.contract', verbose_name='生成的项目合同')),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='intake_drafts_created', to=settings.AUTH_USER_MODEL, verbose_name='创建人')),
                ('inbox_message', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='intake_drafts', to='message_hub.inboxmessage', verbose_name='来源收件箱消息')),
                ('law_firm', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='intake_drafts', to='organization.lawfirm', verbose_name='所属律所')),
            ],
            options={
                'verbose_name': '建项草稿',
                'verbose_name_plural': '建项草稿',
                'ordering': ['-created_at'],
            },
        ),
        migrations.CreateModel(
            name='IntakeDraftCommand',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('seq', models.PositiveIntegerField(verbose_name='序号')),
                ('at', models.DateTimeField(auto_now_add=True, verbose_name='指令时间')),
                ('actor_kind', models.CharField(default='lawyer', max_length=16, verbose_name='操作者类型')),
                ('kind', models.CharField(max_length=32, verbose_name='指令类型')),
                ('payload', models.JSONField(blank=True, default=dict, verbose_name='指令参数')),
                ('result', models.JSONField(blank=True, default=dict, verbose_name='执行结果')),
                ('request_id', models.CharField(blank=True, db_index=True, default='', max_length=64, verbose_name='请求幂等键')),
                ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='intake_draft_commands', to=settings.AUTH_USER_MODEL, verbose_name='操作律师')),
                ('draft', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='commands', to='intake.intakedraft', verbose_name='所属草稿')),
                ('session', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='intake_draft_commands', to='agent.agentsession', verbose_name='来源 Agent 会话')),
            ],
            options={
                'verbose_name': '建项草稿指令',
                'verbose_name_plural': '建项草稿指令',
                'ordering': ['draft', 'seq'],
            },
        ),
        migrations.AddIndex(
            model_name='intakedraft',
            index=models.Index(fields=['status', '-created_at'], name='intake_inta_status_2a2b6e_idx'),
        ),
        migrations.AddIndex(
            model_name='intakedraft',
            index=models.Index(fields=['inbox_message'], name='intake_inta_inbox_m_d37324_idx'),
        ),
        migrations.AddConstraint(
            model_name='intakedraft',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status', 'committed'), _negated=True), ('contract__isnull', False), ('case__isnull', False), _connector='OR'), name='chk_intake_draft_committed_has_target'),
        ),
        migrations.AddConstraint(
            model_name='intakedraftcommand',
            constraint=models.UniqueConstraint(fields=('draft', 'seq'), name='uniq_intake_cmd_draft_seq'),
        ),
        migrations.AddConstraint(
            model_name='intakedraftcommand',
            constraint=models.UniqueConstraint(condition=models.Q(('request_id', ''), _negated=True), fields=('draft', 'request_id'), name='uniq_intake_cmd_request_id'),
        ),
    ]
