"""Outbox worker. SMTP happens outside transaction; unknown outcomes never auto-retry."""
from django.db import transaction
from django.utils import timezone
from django.core.mail import EmailMultiAlternatives as EmailMessage
from .email_notification import html_body
from .models import ApprovalMail, ApprovalRound
from .electronic_approval import OPEN, eligible, pending


def claim(pk):
    with transaction.atomic():
        # Lock order: round then mail, consistent with workflow transitions.
        rid = ApprovalMail.objects.values_list('round_id', flat=True).get(pk=pk)
        round = ApprovalRound.objects.select_for_update().defer('final_pdf').get(pk=rid)
        row = ApprovalMail.objects.select_for_update().select_related('recipient').get(pk=pk)
        if row.state != 'queued':
            return None
        person = next((p for p in round.roster if p['user_id'] == str(row.recipient_id)), None)
        valid = (round.state == row.stage and person and row.recipient.is_active
                 and row.recipient.email == row.email)
        if valid and round.state in OPEN:
            valid = (round.document.diperbarui_pada.isoformat() == round.stamp
                     and eligible(round.document, person, row.recipient)
                     and person['user_id'] in [p['user_id'] for p in pending(round)])
        row.state = 'sending' if valid else 'skipped'
        row.save(update_fields=['state','updated_at'])
        return row if valid else None


def deliver(pk, connection_factory=None):
    # Initialize SMTP before claim: unavailable config leaves notification queued.
    if connection_factory is None:
        from risk.ews_services import smtp_connection
        connection_factory = smtp_connection
    connection, sender = connection_factory()
    row = claim(pk)
    if row is None:
        return False
    state = 'failed'
    try:
        message = EmailMessage(subject=row.subject, body=row.body, from_email=sender,
                               to=[row.email], connection=connection)
        message.attach_alternative(html_body(row.body, row.stage, row.round.url), 'text/html')
        if message.send(fail_silently=False) == 1:
            state = 'sent'
    except Exception:
        # The remote server may have accepted the message before connection failed.
        pass
    ApprovalMail.objects.filter(pk=pk, state='sending').update(state=state, updated_at=timezone.now())
    return state == 'sent'
