"""Create the fixed 5x5 grid and the single shuttle so that `migrate` alone
produces a usable warehouse. Idempotent (get_or_create)."""
from django.db import migrations

COLUMNS = ["A", "B", "C", "D", "E"]
ROWS = [1, 2, 3, 4, 5]


def create_grid(apps, schema_editor):
    Location = apps.get_model("warehouse", "Location")
    Shuttle = apps.get_model("warehouse", "Shuttle")
    for row in ROWS:
        for column in COLUMNS:
            code = f"{column}{row}"
            Location.objects.get_or_create(
                code=code, defaults={"column": column, "row": row, "is_transfer_point": code == "A1"}
            )
    Shuttle.objects.get_or_create(
        identifier="SHUTTLE-01",
        defaults={"status": "IDLE", "battery_percent": 87, "current_location": "A1"},
    )


class Migration(migrations.Migration):
    dependencies = [("warehouse", "0001_initial")]

    operations = [migrations.RunPython(create_grid, migrations.RunPython.noop)]
