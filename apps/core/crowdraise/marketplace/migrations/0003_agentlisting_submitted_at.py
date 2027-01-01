from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("marketplace", "0002_versions_immutable")]

    operations = [
        migrations.AddField(
            model_name="agentlisting",
            name="submitted_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        # Listings submitted before this field existed: the queue is ordered by it, so it must not be empty.
        migrations.RunSQL(
            "UPDATE marketplace_agentlisting SET submitted_at = updated_at WHERE status <> 'draft'",
            migrations.RunSQL.noop,
        ),
    ]
