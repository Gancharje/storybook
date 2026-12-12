from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gateway", "0002_budget"),
    ]

    operations = [
        migrations.AddField(
            model_name="modelcall",
            name="response_digest",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddConstraint(
            model_name="modelcall",
            constraint=models.CheckConstraint(
                condition=models.Q(response_digest="")
                | models.Q(status="succeeded", response_digest__regex=r"^[0-9a-f]{64}$"),
                name="gateway_response_digest",
            ),
        ),
    ]
