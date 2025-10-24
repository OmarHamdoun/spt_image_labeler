from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("labeler", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="project",
            name="is_active",
            field=models.BooleanField(
                default=True,
                help_text="Soft-delete flag; inactive projects stay stored but hidden from owners",
            ),
        ),
        migrations.AlterUniqueTogether(
            name="project",
            unique_together={("name", "owner", "is_active")},
        ),
    ]

