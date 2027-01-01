"""Buyers keep what they bought (MKT-A2): a published snapshot can never be changed, not even by a direct UPDATE."""

from django.db import migrations

FORWARD = """
CREATE OR REPLACE FUNCTION marketplace_version_no_update() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'marketplace listing versions are immutable' USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER marketplace_version_immutable BEFORE UPDATE ON marketplace_agentlistingversion
    FOR EACH ROW EXECUTE FUNCTION marketplace_version_no_update();
"""

REVERSE = """
DROP TRIGGER IF EXISTS marketplace_version_immutable ON marketplace_agentlistingversion;
DROP FUNCTION IF EXISTS marketplace_version_no_update();
"""


class Migration(migrations.Migration):
    dependencies = [("marketplace", "0001_initial")]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
