from django.db import migrations


def clauses():
    for model in ('authorization', 'authorizationevent', 'snapshot'):
        for operation in ('UPDATE', 'DELETE'):
            yield f'raf_{model}_{operation.lower()}', f'BEFORE {operation} ON risk_appetite_riskappetite{model}'
    yield 'raf_authorizationevent_sod', '''BEFORE INSERT ON risk_appetite_riskappetiteauthorizationevent
        WHEN (NEW.action='Requested' AND NEW.actor_id IS NOT
            (SELECT requester_id FROM risk_appetite_riskappetiteauthorization WHERE id=NEW.authorization_id))
        OR (NEW.action!='Requested' AND NEW.actor_id IS
            (SELECT requester_id FROM risk_appetite_riskappetiteauthorization WHERE id=NEW.authorization_id))
        OR EXISTS (SELECT 1 FROM risk_appetite_riskappetiteauthorizationevent
            WHERE authorization_id=NEW.authorization_id AND action='Revoked')
        OR (NEW.action!='Requested' AND NOT EXISTS (SELECT 1 FROM risk_appetite_riskappetiteauthorizationevent
            WHERE authorization_id=NEW.authorization_id AND action='Requested'))
        OR (NEW.action IN ('OwnerApproved','ProviderApproved') AND EXISTS (
            SELECT 1 FROM risk_appetite_riskappetiteauthorizationevent WHERE authorization_id=NEW.authorization_id
            AND actor_id=NEW.actor_id AND action IN ('OwnerApproved','ProviderApproved')))
        OR (NEW.action='ProviderApproved' AND (SELECT kind FROM risk_appetite_riskappetiteauthorization
            WHERE id=NEW.authorization_id)!='cross_unit')'''


def install(apps, editor):
    if editor.connection.vendor != 'sqlite':
        raise RuntimeError('RAF evidence guards require the authorized local SQLite environment.')
    for name, clause in clauses():
        editor.execute(f"CREATE TRIGGER {name} {clause} BEGIN SELECT RAISE(ABORT, 'RAF evidence immutable or separation of duties violated'); END")


def remove(apps, editor):
    for model in ('RiskAppetiteAuthorization', 'RiskAppetiteAuthorizationEvent', 'RiskAppetiteSnapshot'):
        if apps.get_model('risk_appetite', model).objects.using(editor.connection.alias).exists():
            raise RuntimeError('Rollback ditolak: evidence bisnis RAF sudah tersimpan. Gunakan restore backup yang direview; jangan hapus histori.')
    for name, _ in clauses():
        editor.execute(f'DROP TRIGGER {name}')


class Migration(migrations.Migration):
    dependencies = [('risk_appetite', '0004_authorization_and_snapshot')]
    operations = [migrations.RunPython(install, remove)]
