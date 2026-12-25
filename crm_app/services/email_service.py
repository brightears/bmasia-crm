"""
Email Service for BMAsia CRM
Handles all email sending functionality including templates, campaigns, and tracking
"""

import logging
import os
from typing import List, Dict, Optional, Tuple
from datetime import datetime, timedelta
import pytz

from django.core.mail import EmailMultiAlternatives
from django.conf import settings
from django.template.loader import render_to_string
from django.utils import timezone
from django.urls import reverse
from crm_app.dates import business_today
from crm_app.currency_format import format_amount
from django.db import transaction
from django.db.models import Q

from crm_app.models import (
    EmailTemplate, EmailLog, EmailCampaign,
    Contact, Company, Contract, Invoice, Quote, DocumentAttachment,
    EmailSequence, SequenceStep, SequenceEnrollment, SequenceStepExecution
)

from crm_app.api_errors import mail_failure_text
from crm_app.services.exception_safety import describe_mail_exception, log_exception, safe_exception_message

logger = logging.getLogger(__name__)


def assign_message_id(msg, from_email):
    """Give an outgoing message its Message-ID before it is sent and return it.

    Django generates a fresh Message-ID every time ``message()`` is called
    unless one is already among the extra headers, so reading it back after
    sending gives an id that never went out. Setting it here makes the header
    that is sent and the value stored on the EmailLog the same.

    The id's domain is the From address's domain (not the server's host name);
    without a parseable From it falls back to Django's default.
    """
    from email.utils import make_msgid, parseaddr
    from django.core.mail.utils import DNS_NAME
    address = parseaddr(from_email or '')[1]
    domain = address.rsplit('@', 1)[1].strip().lower() if '@' in address else ''
    try:
        domain = domain.encode('idna').decode('ascii') if domain else ''
    except UnicodeError:
        domain = ''
    message_id = make_msgid(domain=domain or DNS_NAME)
    # First among the extra headers, so the header sits where Django put its
    # own Message-ID before (right after Date): only the value changes.
    msg.extra_headers = {'Message-ID': message_id, **{
        k: v for k, v in msg.extra_headers.items() if k.lower() != 'message-id'}}
    return message_id


def contract_followup_candidates():
    """Contracts the unsigned-contract follow-ups (day 5 and day 10 after sent_date) would look at.

    Only Sent contracts: an Active, Cancelled, Expired or Renewed contract is never chased,
    whatever its sent_date says.
    """
    return Contract.objects.filter(status='Sent', sent_date__isnull=False)



def exception_text(exc):
    """The text of a caught exception for what users and EmailLog rows see.

    ``EmailLog.error_message``, sequence execution errors and the detail passed to
    ``mail_failure_text`` go through here. A mail error becomes its type, SMTP code and a
    fixed description (per refused recipient: the domain and the code), never the mail
    server's raw reply, which can echo what it was sent. Any other error keeps its own
    message, unless that message repeats a chained mail error's text: then only its type.
    See crm_app/services/exception_safety.py.
    """
    return describe_mail_exception(exc) or safe_exception_message(exc)


def log_caught_exception(context, exc, mail_level=logging.ERROR, bug_level=logging.ERROR):
    """Log a caught exception: the one place in this module that may log a traceback.

    By the rule in crm_app/services/exception_safety.py: a mail error, or any error chained
    to one, is logged without its chain (a mail traceback carries the server's raw reply);
    any other error is a bug and is logged with its type, message and full traceback.
    crm_app/tests/test_mail_error_text_everywhere.py checks this module's source: every
    except block logs through this function, and nothing else here logs or formats a traceback.
    """
    log_exception(logger, context, exc, mail_level=mail_level, bug_level=bug_level)


class EmailService:
    """Main email service for sending automated emails"""
    
    def __init__(self):
        self.timezone = pytz.timezone(settings.BUSINESS_TIMEZONE)
        self.business_hours_start = settings.BUSINESS_HOURS_START
        self.business_hours_end = settings.BUSINESS_HOURS_END
    
    def is_business_hours(self, target_timezone: str = None) -> bool:
        """Check if current time is within business hours"""
        tz = pytz.timezone(target_timezone) if target_timezone else self.timezone
        now = datetime.now(tz)
        
        # Skip weekends
        if now.weekday() in [5, 6]:  # Saturday, Sunday
            return False
        
        # Check business hours
        return self.business_hours_start <= now.hour < self.business_hours_end
    
    def get_from_email(self, department: str = None) -> str:
        """Get appropriate from email based on department

        Routing:
        - Sales (Contracts, Quotations) → nikki.h@bmasiamusic.com
        - Finance (Invoices, Payment reminders) → pom@bmasiamusic.com
        - Tech Support → keith@bmasiamusic.com
        - Music Design (Seasonal campaigns) → production@bmasiamusic.com
        - Admin (Quarterly follow-ups, Renewals) → norbert@bmasiamusic.com
        """
        department_emails = {
            'Sales': settings.SALES_EMAIL,
            'Finance': settings.FINANCE_EMAIL,
            'Tech': settings.SUPPORT_EMAIL,
            'Music': settings.MUSIC_DESIGN_EMAIL,
            'Admin': settings.ADMIN_EMAIL,
        }

        return department_emails.get(department, settings.DEFAULT_FROM_EMAIL)

    def _get_sequence_sender(self, sequence_type: str) -> str:
        """Get appropriate sender email based on sequence type.

        Routing:
        - Seasonal campaigns (Christmas, CNY, Diwali, etc.) → production@bmasiamusic.com
        - Renewal reminders → nikki.h@bmasiamusic.com (Sales)
        - Payment reminders → pom@bmasiamusic.com (Finance)
        - Quarterly check-ins → norbert@bmasiamusic.com (Default)
        - Manual sequences → norbert@bmasiamusic.com (Default)
        """
        # Seasonal campaigns - all auto_seasonal_* types
        if sequence_type.startswith('auto_seasonal'):
            return settings.MUSIC_DESIGN_EMAIL  # production@bmasiamusic.com

        # Renewal reminders
        if sequence_type == 'auto_renewal':
            return settings.SALES_EMAIL  # nikki.h@bmasiamusic.com

        # Payment reminders
        if sequence_type == 'auto_payment':
            return settings.FINANCE_EMAIL  # pom@bmasiamusic.com

        # Quarterly check-ins and manual sequences use admin email
        return settings.ADMIN_EMAIL  # norbert@bmasiamusic.com

    def _get_smtp_connection_for_sender(self, from_email: str):
        """Get SMTP connection for a specific sender email.

        Looks up User by smtp_email and creates a connection with their credentials.
        Falls back to default SMTP if no matching user found.

        Args:
            from_email: The email address to send from

        Returns:
            EmailBackend connection or None to use default
        """
        from django.core.mail import get_connection
        from crm_app.models import User
        from crm_app.services.mail_watch import MAIL_TIMEOUT

        # Extract email address if it includes display name
        # e.g., "BMAsia Music <norbert@bmasiamusic.com>" -> "norbert@bmasiamusic.com"
        import re
        email_match = re.search(r'<(.+?)>', from_email)
        clean_email = email_match.group(1) if email_match else from_email

        try:
            # Find user with this SMTP email configured
            user = User.objects.filter(smtp_email=clean_email).first()

            if user and user.smtp_password:
                logger.info(f"Using SMTP credentials for {clean_email}")
                return get_connection(
                    backend='django.core.mail.backends.smtp.EmailBackend',
                    host='smtp.gmail.com',
                    port=587,
                    username=user.smtp_email,
                    password=user.smtp_password,
                    use_tls=True,
                    fail_silently=False,
                    timeout=MAIL_TIMEOUT
                )
            else:
                logger.info(f"No SMTP credentials found for {clean_email}, using default")
                return None

        except Exception as e:
            log_caught_exception(f"Error getting SMTP connection for {clean_email}", e, mail_level=logging.WARNING)
            return None

    def _inject_tracking_pixel(self, body_html: str, tracking_token: str) -> str:
        """Inject a 1x1 tracking pixel at the end of the HTML email body."""
        import re
        tracking_url = f"{settings.SITE_URL}/t/{tracking_token}/"
        pixel_html = f'<img src="{tracking_url}" width="1" height="1" style="display:none;border:0;" alt="" />'

        if re.search(r'</body>', body_html, re.IGNORECASE):
            body_html = re.sub(r'</body>', f'{pixel_html}</body>', body_html, flags=re.IGNORECASE, count=1)
        else:
            body_html += pixel_html

        return body_html

    def send_email(
        self,
        to_email: str,
        subject: str,
        body_html: str,
        body_text: str,
        from_email: str = None,
        cc_emails: List[str] = None,
        company: Company = None,
        contact: Contact = None,
        email_type: str = 'manual',
        template: EmailTemplate = None,
        contract: Contract = None,
        invoice: Invoice = None,
        reply_to: str = None,
        attachments: List[DocumentAttachment] = None,
        smtp_connection = None
    ) -> Tuple[bool, str]:
        """
        Send an email and log it
        Returns: (success: bool, message: str)

        Args:
            smtp_connection: Optional custom SMTP connection (for per-user SMTP)
        """
        if not from_email:
            from_email = settings.DEFAULT_FROM_EMAIL

        # Create email log entry
        email_log = EmailLog.objects.create(
            company=company,
            contact=contact,
            email_type=email_type,
            template_used=template,
            from_email=from_email,
            to_email=to_email,
            cc_emails=','.join(cc_emails) if cc_emails else '',
            subject=subject,
            body_html=body_html,
            body_text=body_text,
            contract=contract,
            invoice=invoice,
            status='pending'
        )

        try:
            # Inject tracking pixel into HTML body
            if email_log.tracking_token:
                body_html = self._inject_tracking_pixel(body_html, email_log.tracking_token)

            # Create email message
            msg = EmailMultiAlternatives(
                subject=subject,
                body=body_text,
                from_email=from_email,
                to=[to_email],
                cc=cc_emails or [],
                reply_to=[reply_to] if reply_to else None,
                connection=smtp_connection
            )

            # Add HTML version
            msg.attach_alternative(body_html, "text/html")
            
            # Add tracking headers
            msg.extra_headers['X-BMAsia-Email-ID'] = str(email_log.id)
            msg.extra_headers['List-Unsubscribe'] = self._get_unsubscribe_url(contact)
            
            # Add attachments if provided
            if attachments:
                for attachment in attachments:
                    try:
                        msg.attach_file(attachment.file.path)
                        logger.info(f"Attached file: {attachment.name}")
                    except Exception as e:
                        log_caught_exception(f"Failed to attach file {attachment.name}", e, mail_level=logging.WARNING)
            
            # Send email with a Message-ID fixed beforehand, so the stored id
            # is the one that went out (used for reply matching).
            message_id = assign_message_id(msg, from_email)
            msg.send(fail_silently=False)

        except Exception as e:
            # A mail server's raw reply can echo what it was sent; keep only a fixed description.
            error_msg = exception_text(e)
            email_log.mark_as_failed(error_msg)
            log_caught_exception(f"Failed to send email to {to_email}", e)
            return False, mail_failure_text(None, 'Failed to send email', error_msg)

        # The email has left: from here on this is a success whatever happens to the
        # records, since a caller told of a failure would send it again.
        self._record_sent_email(email_log, message_id, attachments)
        logger.info(f"Email sent successfully to {to_email} - Type: {email_type}")
        return True, "Email sent successfully"

    def _record_sent_email(self, email_log, message_id, attachments):
        """Bookkeeping of an email that has left. Never raises: a failure is logged and noted on the email log."""
        def record():
            email_log.message_id = message_id  # saved with the status
            email_log.mark_as_sent()

        def link_attachments():
            email_log.attachments.set(attachments)

        for action in [record] + ([link_attachments] if attachments else []):
            try:
                with transaction.atomic():
                    action()
            except Exception as e:
                log_caught_exception(f"Email {email_log.pk} was sent, but recording it failed", e)
                try:
                    with transaction.atomic():
                        self._note_incomplete_record(email_log, message_id)
                except Exception as e2:
                    log_caught_exception(f"Email {email_log.pk} was sent, but its log still says pending", e2)

    @staticmethod
    def _note_incomplete_record(email_log, message_id):
        """Mark the log as sent directly and say on it that a part of the record is missing."""
        EmailLog.objects.filter(pk=email_log.pk).update(
            status='sent', sent_at=email_log.sent_at or timezone.now(), message_id=message_id, updated_at=timezone.now(),
            error_message='The email was sent, but a part of its record (note or attachment link) could not be saved.')
    
    def send_template_email(
        self,
        template_type: str,
        contact: Contact,
        context: Dict,
        email_type: str = None,
        **kwargs
    ) -> Tuple[bool, str]:
        """Send email using a template"""
        # Check if contact can receive emails
        if contact.unsubscribed or not contact.receives_notifications:
            return False, "Contact has unsubscribed or notifications disabled"
        
        # Get template
        try:
            template = EmailTemplate.objects.get(
                template_type=template_type,
                language=contact.preferred_language,
                is_active=True
            )
        except EmailTemplate.DoesNotExist:
            # Fallback to English
            try:
                template = EmailTemplate.objects.get(
                    template_type=template_type,
                    language='en',
                    is_active=True
                )
            except EmailTemplate.DoesNotExist:
                return False, f"No active template found for {template_type}"
        
        # Add default context
        context.update({
            'contact_name': contact.name,
            'company_name': contact.company.name,
            'unsubscribe_url': self._get_unsubscribe_url(contact),
            'current_year': datetime.now().year,
        })
        
        # Render template
        rendered = template.render(context)
        
        # Get from email based on template department
        from_email = self.get_from_email(template.department)
        
        # Send email
        return self.send_email(
            to_email=contact.email,
            subject=rendered['subject'],
            body_html=rendered['body_html'],
            body_text=rendered['body_text'],
            from_email=from_email,
            company=contact.company,
            contact=contact,
            email_type=email_type or template_type.split('_')[0],
            template=template,
            **kwargs
        )
    
    def _get_unsubscribe_url(self, contact: Contact) -> str:
        """Generate unsubscribe URL for contact"""
        if contact and contact.unsubscribe_token:
            # This would need to be implemented with proper URL routing
            return f"{settings.SITE_URL}/unsubscribe/{contact.unsubscribe_token}/"
        return ""
    
    def send_renewal_reminders(self) -> Dict[str, int]:
        """Send renewal reminders for contracts expiring soon.
        DISABLED — all renewals handled by Claude Code /renewal-followup skill (since 19.03.2026)."""
        logger.info("Renewal reminders DISABLED — handled by Claude Code desk sessions")
        return {'sent': 0, 'failed': 0, 'skipped': 0}
        # --- DISABLED CODE BELOW ---
        if not self.is_business_hours():
            logger.info("Skipping renewal reminders - outside business hours")
            return {'skipped': 0}
        
        results = {
            'sent': 0,
            'failed': 0,
            'skipped': 0
        }
        
        # Define reminder schedule
        reminder_days = [30, 14, 7, 2]
        
        for days in reminder_days:
            # Find contracts expiring in X days
            target_date = timezone.now().date() + timedelta(days=days)
            
            contracts = Contract.objects.filter(
                status='Active',
                end_date=target_date,
                is_active=True
            ).select_related('company')
            
            for contract in contracts:
                # Check if we already have an active campaign
                campaign = EmailCampaign.objects.filter(
                    contract=contract,
                    campaign_type='renewal_sequence',
                    is_active=True
                ).first()
                
                if not campaign:
                    # Create new campaign
                    campaign = EmailCampaign.objects.create(
                        name=f"Renewal Reminder - {contract.contract_number}",
                        campaign_type='renewal_sequence',
                        company=contract.company,
                        contract=contract,
                        start_date=timezone.now().date(),
                        end_date=contract.end_date
                    )
                
                # Check if we should send email today
                if days == 30:
                    template_type = 'renewal_30_days'
                elif days == 14:
                    template_type = 'renewal_14_days'
                elif days == 7:
                    template_type = 'renewal_7_days'
                else:
                    template_type = 'renewal_urgent'
                
                # Get contacts to notify
                from crm_app.services.recipients import renewal_reminder_contacts
                contacts = renewal_reminder_contacts(contract.company)
                
                for contact in contacts:
                    context = {
                        'contract': contract,
                        'days_until_expiry': days,
                        'contract_value': f"{contract.currency} {contract.value:,.2f}",
                        'monthly_value': f"{contract.currency} {contract.monthly_value:,.2f}",
                        'start_date': contract.start_date.strftime('%B %d, %Y'),
                        'end_date': contract.end_date.strftime('%B %d, %Y'),
                    }
                    
                    success, message = self.send_template_email(
                        template_type=template_type,
                        contact=contact,
                        context=context,
                        email_type='renewal',
                        contract=contract
                    )
                    
                    if success:
                        results['sent'] += 1
                        campaign.emails_sent += 1
                        campaign.last_email_sent = timezone.now()
                        campaign.save()
                    else:
                        results['failed'] += 1
                        logger.error(f"Failed to send renewal reminder: {message}")
        
        return results
    
    def send_payment_reminders(self) -> Dict[str, int]:
        """Send payment reminders for overdue invoices.
        DISABLED — payment follow-ups will be handled by Claude Code Phase 2 (not yet active)."""
        logger.info("Payment reminders DISABLED — pending Phase 2 implementation")
        return {'sent': 0, 'failed': 0, 'skipped': 0}
        # --- DISABLED CODE BELOW ---
        if not self.is_business_hours():
            logger.info("Skipping payment reminders - outside business hours")
            return {'skipped': 0}
        
        results = {
            'sent': 0,
            'failed': 0,
            'skipped': 0
        }
        
        # Find overdue invoices
        overdue_invoices = Invoice.objects.filter(
            status__in=['Sent', 'Overdue'],
            due_date__lt=timezone.now().date()
        ).select_related('contract__company')
        
        for invoice in overdue_invoices:
            days_overdue = (timezone.now().date() - invoice.due_date).days
            
            # Determine which reminder to send
            if days_overdue >= 14 and not invoice.second_reminder_sent:
                template_type = 'payment_reminder_14_days'
                invoice.second_reminder_sent = True
            elif days_overdue >= 7 and not invoice.first_reminder_sent:
                template_type = 'payment_reminder_7_days'
                invoice.first_reminder_sent = True
            elif days_overdue >= 21:
                template_type = 'payment_overdue'
            else:
                results['skipped'] += 1
                continue
            
            # Update invoice status (the same rule as every other writer)
            from crm_app.services.invoice_status import plain_update_refusal
            if invoice.status != 'Overdue' and not plain_update_refusal(invoice.status, 'Overdue'):
                invoice.status = 'Overdue'
            invoice.save()
            
            # Get billing contacts
            from crm_app.services.recipients import payment_reminder_contacts
            contacts = payment_reminder_contacts(invoice.company)
            
            for contact in contacts:
                context = {
                    'invoice': invoice,
                    'days_overdue': days_overdue,
                    'invoice_amount': f"{invoice.currency} {invoice.total_amount:,.2f}",
                    'due_date': invoice.due_date.strftime('%B %d, %Y'),
                    'company_name': invoice.company.name,
                }
                
                success, message = self.send_template_email(
                    template_type=template_type,
                    contact=contact,
                    context=context,
                    email_type='payment',
                    invoice=invoice
                )
                
                if success:
                    results['sent'] += 1
                else:
                    results['failed'] += 1
        
        return results
    
    def send_quote_followups(self) -> Dict[str, int]:
        """Send follow-up reminders for sent quotes that haven't been responded to.
        DISABLED — all follow-ups handled by Claude Code desk sessions (since 18.03.2026)."""
        logger.info("Quote follow-ups DISABLED — handled by Claude Code desk sessions")
        return {'sent': 0, 'failed': 0, 'skipped': 0}
        # --- DISABLED CODE BELOW ---
        if os.environ.get('DISABLE_AUTO_FOLLOWUPS', '').lower() in ('true', '1', 'yes'):
            logger.info("Quote follow-ups disabled via DISABLE_AUTO_FOLLOWUPS")
            return {'skipped': 0}
        if not self.is_business_hours():
            logger.info("Skipping quote follow-ups - outside business hours")
            return {'skipped': 0}

        results = {
            'sent': 0,
            'failed': 0,
            'skipped': 0
        }

        # Find quotes in 'Sent' status with a sent_date
        sent_quotes = Quote.objects.filter(
            status='Sent',
            sent_date__isnull=False
        ).select_related('company', 'contact')

        today = timezone.now().date()

        for quote in sent_quotes:
            days_since_sent = (today - quote.sent_date).days

            # Determine which follow-up to send
            if days_since_sent >= 7 and not quote.second_followup_sent:
                followup_type = 'second'
                quote.second_followup_sent = True
            elif days_since_sent >= 3 and not quote.first_followup_sent:
                followup_type = 'first'
                quote.first_followup_sent = True
            else:
                results['skipped'] += 1
                continue

            quote.save(update_fields=['first_followup_sent', 'second_followup_sent'])

            # Get contact to email — prefer quote contact, fallback to primary
            contact = quote.contact
            if not contact:
                from crm_app.services.recipients import followup_contact
                contact = followup_contact(quote.company, 'quote')

            if not contact or not contact.email:
                results['skipped'] += 1
                continue

            if not contact.receives_notifications or contact.unsubscribed:
                results['skipped'] += 1
                continue

            # Build email content
            quote_value = format_amount(quote.currency, quote.total_value)
            valid_until = quote.valid_until.strftime('%B %d, %Y') if quote.valid_until else 'N/A'

            if followup_type == 'first':
                subject = f"Following up on Quote {quote.quote_number}"
                body = f"""
                <p>Dear {contact.name},</p>
                <p>I hope this message finds you well. I wanted to follow up on the quote we sent you recently.</p>
                <p><strong>Quote:</strong> {quote.quote_number}<br/>
                <strong>Amount:</strong> {quote_value}<br/>
                <strong>Valid Until:</strong> {valid_until}</p>
                <p>If you have any questions or would like to discuss the details, please don't hesitate to reach out.</p>
                <p>Best regards,<br/>BMAsia Team</p>
                """
            else:
                subject = f"Quote {quote.quote_number} — Friendly Reminder"
                body = f"""
                <p>Dear {contact.name},</p>
                <p>Just a friendly reminder about the quote we sent for your review.</p>
                <p><strong>Quote:</strong> {quote.quote_number}<br/>
                <strong>Amount:</strong> {quote_value}<br/>
                <strong>Valid Until:</strong> {valid_until}</p>
                <p>This quote is valid until {valid_until}. We'd love to help you move forward — let us know if you'd like any adjustments or have questions.</p>
                <p>Best regards,<br/>BMAsia Team</p>
                """

            try:
                success, message = self.send_email(
                    to_email=contact.email,
                    subject=subject,
                    body_html=body,
                    body_text=f"Follow-up on Quote {quote.quote_number}",
                    company=quote.company,
                    contact=contact,
                    email_type='quote_followup',
                )

                if success:
                    results['sent'] += 1
                    logger.info(f"Sent {followup_type} follow-up for quote {quote.quote_number}")
                else:
                    results['failed'] += 1
                    logger.warning(f"Failed to send follow-up for quote {quote.quote_number}: {message}")
            except Exception as e:
                results['failed'] += 1
                log_caught_exception(f"Error sending follow-up for quote {quote.quote_number}", e)

        logger.info(f"Quote follow-ups: {results}")
        return results

    def send_contract_followups(self) -> Dict[str, int]:
        """Send follow-up reminders for sent contracts that haven't been signed.
        DISABLED — all follow-ups handled by Claude Code desk sessions (since 18.03.2026)."""
        logger.info("Contract follow-ups DISABLED — handled by Claude Code desk sessions")
        return {'sent': 0, 'failed': 0, 'skipped': 0}
        # --- DISABLED CODE BELOW ---
        if os.environ.get('DISABLE_AUTO_FOLLOWUPS', '').lower() in ('true', '1', 'yes'):
            logger.info("Contract follow-ups disabled via DISABLE_AUTO_FOLLOWUPS")
            return {'skipped': 0}
        if not self.is_business_hours():
            logger.info("Skipping contract follow-ups - outside business hours")
            return {'skipped': 0}

        results = {
            'sent': 0,
            'failed': 0,
            'skipped': 0
        }

        # Find contracts in 'Sent' status with a sent_date
        sent_contracts = contract_followup_candidates().select_related('company')

        today = timezone.now().date()

        for contract in sent_contracts:
            days_since_sent = (today - contract.sent_date).days

            # Determine which follow-up to send
            if days_since_sent >= 10 and not contract.second_followup_sent:
                followup_type = 'second'
                contract.second_followup_sent = True
            elif days_since_sent >= 5 and not contract.first_followup_sent:
                followup_type = 'first'
                contract.first_followup_sent = True
            else:
                results['skipped'] += 1
                continue

            contract.save(update_fields=['first_followup_sent', 'second_followup_sent'])

            # Get contact to email
            from crm_app.services.recipients import followup_contact
            contact = followup_contact(contract.company, 'contract')

            if not contact or not contact.email:
                results['skipped'] += 1
                continue

            # Build email content
            contract_value = format_amount(contract.currency, contract.value)

            if followup_type == 'first':
                subject = f"Following up on Contract {contract.contract_number}"
                body = f"""
                <p>Dear {contact.name},</p>
                <p>I hope this message finds you well. I wanted to follow up on the contract we sent you recently.</p>
                <p><strong>Contract:</strong> {contract.contract_number}<br/>
                <strong>Amount:</strong> {contract_value}<br/>
                <strong>Period:</strong> {contract.start_date.strftime('%B %d, %Y')} - {contract.end_date.strftime('%B %d, %Y')}</p>
                <p>If you have any questions or need any changes, please don't hesitate to reach out. We're happy to walk you through the details.</p>
                <p>Best regards,<br/>BMAsia Team</p>
                """
            else:
                subject = f"Contract {contract.contract_number} — Friendly Reminder"
                body = f"""
                <p>Dear {contact.name},</p>
                <p>Just a friendly reminder about the contract we sent for your review.</p>
                <p><strong>Contract:</strong> {contract.contract_number}<br/>
                <strong>Amount:</strong> {contract_value}<br/>
                <strong>Period:</strong> {contract.start_date.strftime('%B %d, %Y')} - {contract.end_date.strftime('%B %d, %Y')}</p>
                <p>We'd love to get things set up for you. If there's anything we can clarify or adjust, please let us know.</p>
                <p>Best regards,<br/>BMAsia Team</p>
                """

            try:
                success, message = self.send_email(
                    to_email=contact.email,
                    subject=subject,
                    body_html=body,
                    body_text=f"Follow-up on Contract {contract.contract_number}",
                    company=contract.company,
                    contact=contact,
                    email_type='contract_followup',
                )

                if success:
                    results['sent'] += 1
                    logger.info(f"Sent {followup_type} follow-up for contract {contract.contract_number}")
                else:
                    results['failed'] += 1
                    logger.warning(f"Failed to send follow-up for contract {contract.contract_number}: {message}")
            except Exception as e:
                results['failed'] += 1
                log_caught_exception(f"Error sending follow-up for contract {contract.contract_number}", e)

        logger.info(f"Contract follow-ups: {results}")
        return results

    def send_quarterly_checkins(self) -> Dict[str, int]:
        """Send quarterly check-in emails"""
        from crm_app.cara_ownership import legacy_quarterly_enabled
        if not legacy_quarterly_enabled():
            logger.info("CRM quarterly sender held by dedicated Cara ownership")
            return {'sent': 0, 'failed': 0, 'skipped': 0, 'held_by_cara': 1}
        results = {
            'sent': 0,
            'failed': 0,
            'skipped': 0
        }

        # Find companies due for quarterly check-in
        three_months_ago = timezone.now().date() - timedelta(days=90)

        companies = Company.objects.filter(
            is_active=True,
            contracts__is_active=True,
            contracts__status='Active'
        ).exclude(
            email_logs__email_type='quarterly',
            email_logs__created_at__gte=three_months_ago
        ).distinct()

        for company in companies:
            # Skip companies with no zones linked — the quarterly template
            # otherwise renders "Active Zones: 0 of 0 zones" which is an
            # embarrassing data-incomplete signal to the customer. Caught
            # 08.05.2026 on RIU Plaza NYC during Nina's Track A audit; see
            # data/drafts/crm-bug-zone-count-zero-of-zero-2026-05-08.md in
            # the BMAsia-Emails repo.
            zone_total = company.zones.count()
            if zone_total == 0:
                logger.warning(
                    "quarterly_checkin: skipping company %s (id=%s) — no zones "
                    "linked (soundtrack_account_id=%r). Fix: link the SYB "
                    "account or sync zones, then it will re-enter the next "
                    "quarterly cycle.",
                    company.name, company.id, company.soundtrack_account_id,
                )
                results['skipped'] = results.get('skipped', 0) + 1
                continue

            # Get contacts for quarterly updates
            from crm_app.services.recipients import quarterly_checkin_contacts
            contacts = quarterly_checkin_contacts(company)

            for contact in contacts:
                context = {
                    'company': company,
                    'zone_count': company.zones.count(),
                    'active_zones': company.zones.filter(status='online').count(),
                }

                success, message = self.send_template_email(
                    template_type='quarterly_checkin',
                    contact=contact,
                    context=context,
                    email_type='quarterly'
                )

                if success:
                    results['sent'] += 1
                else:
                    results['failed'] += 1

        return results

    def send_quote_email(
        self,
        quote_id,
        recipients=None,
        cc=None,
        subject=None,
        body=None,
        sender='admin',
        request=None
    ) -> Tuple[bool, str]:
        """
        Send quote email with PDF attachment

        Args:
            quote_id: ID of the quote to send
            recipients: List of email addresses (optional, defaults to company contacts)
            subject: Custom subject line (optional, uses template if not provided)
            body: Custom body text (optional, uses template if not provided)
            sender: Sender key from EMAIL_SENDERS config (legacy, will be replaced by request.user)
            request: HTTP request object (for per-user SMTP authentication)

        Returns:
            Tuple of (success: bool, message: str)
        """
        caller_request = request  # 'request' is replaced below by the PDF's own request
        from crm_app.models import Quote
        from django.conf import settings
        from django.core.mail import get_connection
        import io

        # Get quote
        try:
            quote = Quote.objects.select_related('company', 'contact').get(id=quote_id)
        except Quote.DoesNotExist:
            return False, f"Quote with ID {quote_id} not found"

        # Get recipients
        if not recipients:
            from crm_app.services.recipients import no_recipient_message, quote_recipients
            recipients = quote_recipients(quote.company)
            if not recipients:
                return False, no_recipient_message(quote.company, 'quote')

        if not recipients:
            return False, "No recipients found for this quote"

        # Get user's SMTP configuration (per-user SMTP)
        smtp_connection = None
        if request and request.user.is_authenticated:
            user_smtp = request.user.get_smtp_config()
            if user_smtp:
                # Use user's own SMTP credentials
                try:
                    smtp_connection = get_connection(
                        host=user_smtp['host'],
                        port=user_smtp['port'],
                        username=user_smtp['email'],
                        password=user_smtp['password'],
                        use_tls=user_smtp['use_tls'],
                    )
                    from_email = user_smtp['email']
                    sender_name = request.user.get_full_name() or request.user.username
                except Exception as e:
                    log_caught_exception("Failed to create user SMTP connection", e)
                    # Fall back to default
                    sender_config = settings.EMAIL_SENDERS.get(sender, settings.EMAIL_SENDERS['admin'])
                    from_email = f"{sender_config['display']} <{sender_config['email']}>"
                    sender_name = sender_config['name']
            else:
                # User has no SMTP configured, use default
                sender_config = settings.EMAIL_SENDERS.get(sender, settings.EMAIL_SENDERS['admin'])
                from_email = f"{sender_config['display']} <{sender_config['email']}>"
                sender_name = sender_config['name']
        else:
            # No authenticated user, use legacy sender config
            sender_config = settings.EMAIL_SENDERS.get(sender, settings.EMAIL_SENDERS['admin'])
            from_email = f"{sender_config['display']} <{sender_config['email']}>"
            sender_name = sender_config['name']

        # Prepare context for template
        context = {
            'company_name': quote.company.legal_entity_name or quote.company.name,
            'contact_name': quote.contact.name if quote.contact else 'Valued Customer',
            'document_number': quote.quote_number,
            'amount': f"{quote.currency} {quote.total_value:,.2f}",
            'valid_until': quote.valid_until.strftime('%B %d, %Y'),
            'sender_name': sender_name,
            'current_year': datetime.now().year,
        }

        # Use template if subject/body not provided
        if not subject or not body:
            try:
                template = EmailTemplate.objects.get(
                    template_type='quote_send',
                    is_active=True
                )
                rendered = template.render(context)
                if not subject:
                    subject = rendered['subject']
                if not body:
                    body = rendered['body_text']
                    body_html = rendered['body_html']
            except EmailTemplate.DoesNotExist:
                # Fallback to default
                if not subject:
                    subject = f"Quote {quote.quote_number} from BMAsia Music"
                if not body:
                    body = f"Dear {context['contact_name']},\n\nPlease find attached quote {quote.quote_number} for {context['company_name']}.\n\nTotal Amount: {context['amount']}\nValid Until: {context['valid_until']}\n\nBest regards,\n{context['sender_name']}\nBMAsia Music"
                    body_html = body.replace('\n', '<br/>')
        else:
            body_html = body.replace('\n', '<br/>')

        # Generate PDF
        try:
            from django.test import RequestFactory
            from rest_framework.request import Request as DRFRequest
            from crm_app.views import QuoteViewSet
            from django.contrib.auth.models import AnonymousUser

            factory = RequestFactory()
            django_request = factory.get(f'/api/quotes/{quote.id}/pdf/')
            django_request.user = AnonymousUser()

            # Wrap in DRF Request to get query_params
            request = DRFRequest(django_request)

            viewset = QuoteViewSet()
            viewset.request = request
            viewset.kwargs = {'pk': quote.id}
            viewset.action = 'pdf'

            pdf_response = viewset.pdf(request, pk=quote.id)
            pdf_data = pdf_response.content
            pdf_filename = f"Quote_{quote.quote_number}.pdf"
        except Exception as e:
            log_caught_exception(f"Failed to generate PDF for quote {quote.quote_number}", e)
            return False, mail_failure_text(caller_request, 'Failed to generate the PDF', exception_text(e))

        # Send to each recipient
        success_count = 0
        error_messages = []
        for recipient in recipients:
            try:
                # Find contact for this email
                contact = quote.company.contacts.filter(email=recipient).first()

                # Determine actual from_email for logging (extract from display format if needed)
                log_from_email = from_email
                if '<' in from_email and '>' in from_email:
                    log_from_email = from_email.split('<')[1].split('>')[0]

                # Create email log BEFORE send (for tracking pixel)
                email_log = EmailLog.objects.create(
                    company=quote.company,
                    contact=contact,
                    email_type='quote_send',
                    from_email=log_from_email,
                    to_email=recipient,
                    cc_emails=','.join(cc) if cc else '',
                    subject=subject,
                    body_html=body_html,
                    body_text=body,
                    status='pending',
                    quote=quote
                )

                # Inject tracking pixel
                tracked_html = self._inject_tracking_pixel(body_html, email_log.tracking_token)

                # Create email message
                msg = EmailMultiAlternatives(
                    subject=subject,
                    body=body,
                    from_email=from_email,
                    to=[recipient],
                    cc=cc or [],
                    connection=smtp_connection
                )

                # Add HTML version with tracking pixel
                msg.attach_alternative(tracked_html, "text/html")

                # Attach PDF
                msg.attach(pdf_filename, pdf_data, 'application/pdf')

                # Add tracking headers
                msg.extra_headers['X-BMAsia-Email-ID'] = f'quote_{quote.id}'
                if contact:
                    msg.extra_headers['List-Unsubscribe'] = self._get_unsubscribe_url(contact)

                # Send email
                message_id = assign_message_id(msg, from_email)
                msg.send(fail_silently=False)

                # Mark as sent (mark_as_sent saves the row, Message-ID included)
                email_log.message_id = message_id
                email_log.mark_as_sent()

                success_count += 1
                logger.info(f"Quote email sent successfully to {recipient}")

            except Exception as e:
                error_msg = exception_text(e)
                log_caught_exception(f"Failed to send quote email to {recipient}", e)
                error_messages.append(f"{recipient}: {error_msg}")
                # Mark log as failed if it was created
                if 'email_log' in locals() and email_log and email_log.status == 'pending':
                    email_log.mark_as_failed(error_msg)

        # Update quote status
        if success_count > 0:
            quote.status = 'Sent'
            quote.sent_date = business_today()
            quote.save()

            return True, f"Quote sent successfully to {success_count} recipient(s)"
        else:
            detailed_errors = '; '.join(error_messages) if error_messages else 'Unknown error'
            return False, mail_failure_text(caller_request, 'Failed to send the quote to any recipient', detailed_errors)

    def send_contract_email(
        self,
        contract_id,
        recipients=None,
        cc=None,
        subject=None,
        body=None,
        sender='admin',
        request=None
    ) -> Tuple[bool, str | Dict]:
        """
        Send contract email with PDF attachment

        Args:
            contract_id: ID of the contract to send
            recipients: List of email addresses (optional, defaults to company contacts)
            subject: Custom subject line (optional, uses template if not provided)
            body: Custom body text (optional, uses template if not provided)
            sender: Sender key from EMAIL_SENDERS config (legacy, will be replaced by request.user)
            request: HTTP request object (for per-user SMTP authentication)

        Returns:
            Tuple of (success: bool, message: str), or a structured PDF
            blocker payload when attachment generation is unsafe.
        """
        from django.conf import settings
        from django.core.mail import get_connection

        # Get contract
        try:
            contract = Contract.objects.select_related('company').get(id=contract_id)
        except Contract.DoesNotExist:
            return False, f"Contract with ID {contract_id} not found"

        # Get recipients
        if not recipients:
            from crm_app.services.recipients import contract_recipients, no_recipient_message
            recipients = contract_recipients(contract.company)
            if not recipients:
                return False, no_recipient_message(contract.company, 'contract')

        if not recipients:
            return False, "No recipients found for this contract"

        # Get user's SMTP configuration (per-user SMTP)
        smtp_connection = None
        if request and request.user.is_authenticated:
            user_smtp = request.user.get_smtp_config()
            if user_smtp:
                # Use user's own SMTP credentials
                try:
                    smtp_connection = get_connection(
                        host=user_smtp['host'],
                        port=user_smtp['port'],
                        username=user_smtp['email'],
                        password=user_smtp['password'],
                        use_tls=user_smtp['use_tls'],
                    )
                    from_email = user_smtp['email']
                    sender_name = request.user.get_full_name() or request.user.username
                except Exception as e:
                    log_caught_exception("Failed to create user SMTP connection", e)
                    # Fall back to default
                    sender_config = settings.EMAIL_SENDERS.get(sender, settings.EMAIL_SENDERS['admin'])
                    from_email = f"{sender_config['display']} <{sender_config['email']}>"
                    sender_name = sender_config['name']
            else:
                # User has no SMTP configured, use default
                sender_config = settings.EMAIL_SENDERS.get(sender, settings.EMAIL_SENDERS['admin'])
                from_email = f"{sender_config['display']} <{sender_config['email']}>"
                sender_name = sender_config['name']
        else:
            # No authenticated user, use legacy sender config
            sender_config = settings.EMAIL_SENDERS.get(sender, settings.EMAIL_SENDERS['admin'])
            from_email = f"{sender_config['display']} <{sender_config['email']}>"
            sender_name = sender_config['name']

        # Prepare context for template
        context = {
            'company_name': contract.company.legal_entity_name or contract.company.name,
            'contact_name': 'Valued Customer',
            'document_number': contract.contract_number,
            'amount': f"{contract.currency} {contract.value:,.2f}",
            'valid_until': contract.end_date.strftime('%B %d, %Y'),
            'sender_name': sender_name,
            'current_year': datetime.now().year,
        }

        # Use template if subject/body not provided
        if not subject or not body:
            try:
                template = EmailTemplate.objects.get(
                    template_type='contract_send',
                    is_active=True
                )
                rendered = template.render(context)
                if not subject:
                    subject = rendered['subject']
                if not body:
                    body = rendered['body_text']
                    body_html = rendered['body_html']
            except EmailTemplate.DoesNotExist:
                # Fallback to default
                if not subject:
                    subject = f"Contract {contract.contract_number} from BMAsia Music"
                if not body:
                    body = f"Dear {context['contact_name']},\n\nPlease find attached contract {contract.contract_number} for {context['company_name']}.\n\nContract Value: {context['amount']}\nValid Until: {context['valid_until']}\n\nBest regards,\n{context['sender_name']}\nBMAsia Music"
                    body_html = body.replace('\n', '<br/>')
        else:
            body_html = body.replace('\n', '<br/>')

        # Generate PDF using the same viewset logic as the download endpoint
        try:
            from django.test import RequestFactory
            from rest_framework.request import Request as DRFRequest
            from crm_app.views import ContractViewSet
            from django.contrib.auth.models import AnonymousUser

            factory = RequestFactory()
            django_request = factory.get(f'/api/contracts/{contract.id}/pdf/')
            django_request.user = AnonymousUser()
            pdf_request = DRFRequest(django_request)

            viewset = ContractViewSet()
            viewset.request = pdf_request
            viewset.kwargs = {'pk': contract.id}
            viewset.action = 'pdf'

            pdf_response = viewset.pdf(pdf_request, pk=contract.id)
            if pdf_response.status_code != 200:
                payload = getattr(pdf_response, 'data', None)
                if isinstance(payload, dict):
                    return False, {
                        **payload,
                        'status_code': pdf_response.status_code,
                    }
                return False, f'Contract PDF generation was blocked (HTTP {pdf_response.status_code})'
            pdf_data = pdf_response.content
            pdf_filename = f"Contract_{contract.contract_number}.pdf"
        except Exception as e:
            log_caught_exception(f"Failed to generate PDF for contract {contract.contract_number}", e)
            return False, mail_failure_text(request, 'Failed to generate the PDF', exception_text(e))

        # Send to each recipient
        success_count = 0
        error_messages = []
        for recipient in recipients:
            try:
                # Find contact for this email
                contact = contract.company.contacts.filter(email=recipient).first()

                # Determine actual from_email for logging
                log_from_email = from_email
                if '<' in from_email and '>' in from_email:
                    log_from_email = from_email.split('<')[1].split('>')[0]

                # Create email log BEFORE send (for tracking pixel)
                email_log = EmailLog.objects.create(
                    company=contract.company,
                    contact=contact,
                    email_type='contract_send',
                    from_email=log_from_email,
                    to_email=recipient,
                    cc_emails=','.join(cc) if cc else '',
                    subject=subject,
                    body_html=body_html,
                    body_text=body,
                    status='pending',
                    contract=contract
                )

                # Inject tracking pixel
                tracked_html = self._inject_tracking_pixel(body_html, email_log.tracking_token)

                # Create email message
                msg = EmailMultiAlternatives(
                    subject=subject,
                    body=body,
                    from_email=from_email,
                    to=[recipient],
                    cc=cc or [],
                    connection=smtp_connection
                )

                # Add HTML version with tracking pixel
                msg.attach_alternative(tracked_html, "text/html")

                # Attach PDF
                msg.attach(pdf_filename, pdf_data, 'application/pdf')

                # Add tracking headers
                msg.extra_headers['X-BMAsia-Email-ID'] = f'contract_{contract.id}'
                if contact:
                    msg.extra_headers['List-Unsubscribe'] = self._get_unsubscribe_url(contact)

                # Send email
                message_id = assign_message_id(msg, from_email)
                msg.send(fail_silently=False)

                # Mark as sent (mark_as_sent saves the row, Message-ID included)
                email_log.message_id = message_id
                email_log.mark_as_sent()

                success_count += 1
                logger.info(f"Contract email sent successfully to {recipient}")

            except Exception as e:
                error_msg = exception_text(e)
                log_caught_exception(f"Failed to send contract email to {recipient}", e)
                error_messages.append(f"{recipient}: {error_msg}")
                if 'email_log' in locals() and email_log and email_log.status == 'pending':
                    email_log.mark_as_failed(error_msg)

        # Only a Draft becomes Sent. Any other contract keeps its status, so sending a copy of a
        # running contract does not put it back to unsigned. Read again under a lock: it may have
        # been signed while the PDF was made and the email went out.
        if success_count > 0:
            with transaction.atomic():
                contract = Contract.objects.select_for_update().get(pk=contract.pk)
                if contract.status in ('Draft', 'Sent'):
                    contract.status = 'Sent'
                    contract.save()  # stamps sent_date when there is none

            return True, f"Contract sent successfully to {success_count} recipient(s)"
        else:
            detailed_errors = '; '.join(error_messages) if error_messages else 'Unknown error'
            return False, mail_failure_text(request, 'Failed to send the contract to any recipient', detailed_errors)

    def send_invoice_email(
        self,
        invoice_id,
        recipients=None,
        cc=None,
        subject=None,
        body=None,
        sender='admin',
        request=None
    ) -> Tuple[bool, str]:
        """
        Send invoice email with PDF attachment

        Args:
            invoice_id: ID of the invoice to send
            recipients: List of email addresses (optional, defaults to company contacts)
            subject: Custom subject line (optional, uses template if not provided)
            body: Custom body text (optional, uses template if not provided)
            sender: Sender key from EMAIL_SENDERS config (legacy, will be replaced by request.user)
            request: HTTP request object (for per-user SMTP authentication)

        Returns:
            Tuple of (success: bool, message: str)
        """
        caller_request = request  # 'request' is replaced below by the PDF's own request
        from django.conf import settings
        from django.core.mail import get_connection

        # Get invoice
        try:
            invoice = Invoice.objects.select_related('company', 'contract').get(id=invoice_id)
        except Invoice.DoesNotExist:
            return False, f"Invoice with ID {invoice_id} not found"

        from crm_app.services.invoice_status import send_refusal
        refusal = send_refusal(invoice.status)
        if refusal:
            return False, refusal

        company = invoice.company

        # Get recipients - billing contacts first, then other contacts set to receive invoices
        if not recipients:
            from crm_app.services.recipients import invoice_recipients, no_recipient_message
            recipients = invoice_recipients(company)
            if not recipients:
                return False, no_recipient_message(company, 'invoice')

        if not recipients:
            return False, "No recipients found for this invoice"

        # Get user's SMTP configuration (per-user SMTP)
        smtp_connection = None
        if request and request.user.is_authenticated:
            user_smtp = request.user.get_smtp_config()
            if user_smtp:
                # Use user's own SMTP credentials
                try:
                    smtp_connection = get_connection(
                        host=user_smtp['host'],
                        port=user_smtp['port'],
                        username=user_smtp['email'],
                        password=user_smtp['password'],
                        use_tls=user_smtp['use_tls'],
                    )
                    from_email = user_smtp['email']
                    sender_name = request.user.get_full_name() or request.user.username
                except Exception as e:
                    log_caught_exception("Failed to create user SMTP connection", e)
                    # Fall back to default
                    sender_config = settings.EMAIL_SENDERS.get(sender, settings.EMAIL_SENDERS['admin'])
                    from_email = f"{sender_config['display']} <{sender_config['email']}>"
                    sender_name = sender_config['name']
            else:
                # User has no SMTP configured, use default
                sender_config = settings.EMAIL_SENDERS.get(sender, settings.EMAIL_SENDERS['admin'])
                from_email = f"{sender_config['display']} <{sender_config['email']}>"
                sender_name = sender_config['name']
        else:
            # No authenticated user, use legacy sender config
            sender_config = settings.EMAIL_SENDERS.get(sender, settings.EMAIL_SENDERS['admin'])
            from_email = f"{sender_config['display']} <{sender_config['email']}>"
            sender_name = sender_config['name']

        # Prepare context for template
        context = {
            'company_name': company.legal_entity_name or company.name,
            'contact_name': 'Valued Customer',
            'document_number': invoice.invoice_number,
            'amount': f"{invoice.currency} {invoice.total_amount:,.2f}",
            'valid_until': invoice.due_date.strftime('%B %d, %Y'),
            'sender_name': sender_name,
            'current_year': datetime.now().year,
        }

        # Use template if subject/body not provided
        if not subject or not body:
            try:
                template = EmailTemplate.objects.get(
                    template_type='invoice_send',
                    is_active=True
                )
                rendered = template.render(context)
                if not subject:
                    subject = rendered['subject']
                if not body:
                    body = rendered['body_text']
                    body_html = rendered['body_html']
            except EmailTemplate.DoesNotExist:
                # Fallback to default
                if not subject:
                    subject = f"Invoice {invoice.invoice_number} from BMAsia Music"
                if not body:
                    body = f"Dear {context['contact_name']},\n\nPlease find attached invoice {invoice.invoice_number} for {context['company_name']}.\n\nAmount Due: {context['amount']}\nDue Date: {context['valid_until']}\n\nBest regards,\n{context['sender_name']}\nBMAsia Music"
                    body_html = body.replace('\n', '<br/>')
        else:
            body_html = body.replace('\n', '<br/>')

        # Generate PDF
        try:
            from django.test import RequestFactory
            from rest_framework.request import Request as DRFRequest
            from crm_app.views import InvoiceViewSet
            from django.contrib.auth.models import AnonymousUser

            factory = RequestFactory()
            django_request = factory.get(f'/api/invoices/{invoice.id}/pdf/')
            django_request.user = AnonymousUser()

            # Wrap in DRF Request to get query_params
            request = DRFRequest(django_request)

            viewset = InvoiceViewSet()
            viewset.request = request
            viewset.kwargs = {'pk': invoice.id}
            viewset.action = 'pdf'

            pdf_response = viewset.pdf(request, pk=invoice.id)
            pdf_data = pdf_response.content
            pdf_filename = f"Invoice_{invoice.invoice_number}.pdf"
        except Exception as e:
            log_caught_exception(f"Failed to generate PDF for invoice {invoice.invoice_number}", e)
            return False, mail_failure_text(caller_request, 'Failed to generate the PDF', exception_text(e))

        # Send to each recipient
        success_count = 0
        error_messages = []
        for recipient in recipients:
            try:
                # Find contact for this email
                contact = company.contacts.filter(email=recipient).first()

                # Determine actual from_email for logging
                log_from_email = from_email
                if '<' in from_email and '>' in from_email:
                    log_from_email = from_email.split('<')[1].split('>')[0]

                # Create email log BEFORE send (for tracking pixel)
                email_log = EmailLog.objects.create(
                    company=company,
                    contact=contact,
                    email_type='invoice_send',
                    from_email=log_from_email,
                    to_email=recipient,
                    cc_emails=','.join(cc) if cc else '',
                    subject=subject,
                    body_html=body_html,
                    body_text=body,
                    status='pending',
                    invoice=invoice
                )

                # Inject tracking pixel
                tracked_html = self._inject_tracking_pixel(body_html, email_log.tracking_token)

                # Create email message
                msg = EmailMultiAlternatives(
                    subject=subject,
                    body=body,
                    from_email=from_email,
                    to=[recipient],
                    cc=cc or [],
                    connection=smtp_connection
                )

                # Add HTML version with tracking pixel
                msg.attach_alternative(tracked_html, "text/html")

                # Attach PDF
                msg.attach(pdf_filename, pdf_data, 'application/pdf')

                # Add tracking headers
                msg.extra_headers['X-BMAsia-Email-ID'] = f'invoice_{invoice.id}'
                if contact:
                    msg.extra_headers['List-Unsubscribe'] = self._get_unsubscribe_url(contact)

                # Send email
                message_id = assign_message_id(msg, from_email)
                msg.send(fail_silently=False)

                # Mark as sent (mark_as_sent saves the row, Message-ID included)
                email_log.message_id = message_id
                email_log.mark_as_sent()

                success_count += 1
                logger.info(f"Invoice email sent successfully to {recipient}")

            except Exception as e:
                error_msg = exception_text(e)
                log_caught_exception(f"Failed to send invoice email to {recipient}", e)
                error_messages.append(f"{recipient}: {error_msg}")
                if 'email_log' in locals() and email_log and email_log.status == 'pending':
                    email_log.mark_as_failed(error_msg)

        # Draft becomes Sent; a resend leaves the status alone (crm_app/services/invoice_status.py).
        if success_count > 0:
            from crm_app.services.invoice_status import record_send
            record_send(invoice)

            return True, f"Invoice sent successfully to {success_count} recipient(s)"
        else:
            detailed_errors = '; '.join(error_messages) if error_messages else 'Unknown error'
            return False, mail_failure_text(caller_request, 'Failed to send the invoice to any recipient', detailed_errors)

    def send_receipt_email(
        self,
        invoice_id,
        recipients=None,
        cc=None,
        subject=None,
        body=None,
        sender='admin',
        request=None
    ) -> Tuple[bool, str]:
        """
        Send receipt/tax invoice email with PDF attachment.
        Mirrors send_invoice_email but uses receipt_pdf endpoint and receipt-specific defaults.
        """
        from django.conf import settings
        from django.core.mail import get_connection

        # Get invoice
        try:
            invoice = Invoice.objects.select_related('company', 'contract').get(id=invoice_id)
        except Invoice.DoesNotExist:
            return False, f"Invoice with ID {invoice_id} not found"

        if not invoice.receipt_number:
            return False, "No receipt number generated for this invoice"

        company = invoice.company

        # Get recipients - contacts set to receive invoice emails
        if not recipients:
            from crm_app.services.recipients import no_recipient_message, receipt_recipients
            recipients = receipt_recipients(company)
            if not recipients:
                return False, no_recipient_message(company, 'receipt')

        if not recipients:
            return False, "No recipients found for this receipt"

        # Get user's SMTP configuration (per-user SMTP)
        smtp_connection = None
        if request and request.user.is_authenticated:
            user_smtp = request.user.get_smtp_config()
            if user_smtp:
                try:
                    smtp_connection = get_connection(
                        host=user_smtp['host'],
                        port=user_smtp['port'],
                        username=user_smtp['email'],
                        password=user_smtp['password'],
                        use_tls=user_smtp['use_tls'],
                    )
                    from_email = user_smtp['email']
                    sender_name = request.user.get_full_name() or request.user.username
                except Exception as e:
                    log_caught_exception("Failed to create user SMTP connection", e)
                    sender_config = settings.EMAIL_SENDERS.get(sender, settings.EMAIL_SENDERS['admin'])
                    from_email = f"{sender_config['display']} <{sender_config['email']}>"
                    sender_name = sender_config['name']
            else:
                sender_config = settings.EMAIL_SENDERS.get(sender, settings.EMAIL_SENDERS['admin'])
                from_email = f"{sender_config['display']} <{sender_config['email']}>"
                sender_name = sender_config['name']
        else:
            sender_config = settings.EMAIL_SENDERS.get(sender, settings.EMAIL_SENDERS['admin'])
            from_email = f"{sender_config['display']} <{sender_config['email']}>"
            sender_name = sender_config['name']

        # Default subject and body for receipt
        if not subject:
            subject = f"Receipt/Tax Invoice {invoice.receipt_number} from BMAsia Music"
        if not body:
            body = (
                f"Dear Valued Customer,\n\n"
                f"Thank you for your payment. Please find attached your Receipt/Tax Invoice "
                f"{invoice.receipt_number} for {company.legal_entity_name or company.name}.\n\n"
                f"Amount Paid: {invoice.currency} {invoice.total_amount:,.2f}\n"
                f"Payment Date: {invoice.paid_date.strftime('%B %d, %Y') if invoice.paid_date else 'N/A'}\n"
                f"Original Invoice: {invoice.invoice_number}\n\n"
                f"Best regards,\n{sender_name}\nBMAsia Music"
            )
        body_html = body.replace('\n', '<br/>')

        # Generate receipt PDF using the viewset's receipt_pdf action
        try:
            from django.test import RequestFactory
            from rest_framework.request import Request as DRFRequest
            from crm_app.views import InvoiceViewSet
            from django.contrib.auth.models import AnonymousUser

            factory = RequestFactory()
            django_request = factory.get(f'/api/invoices/{invoice.id}/receipt-pdf/')
            django_request.user = AnonymousUser()
            pdf_request = DRFRequest(django_request)

            viewset = InvoiceViewSet()
            viewset.request = pdf_request
            viewset.kwargs = {'pk': invoice.id}
            viewset.action = 'receipt_pdf'

            pdf_response = viewset.receipt_pdf(pdf_request, pk=invoice.id)
            pdf_data = pdf_response.content
            pdf_filename = f"Receipt_Tax_Invoice_{invoice.receipt_number}.pdf"
        except Exception as e:
            log_caught_exception(f"Failed to generate receipt PDF for {invoice.receipt_number}", e)
            return False, mail_failure_text(request, 'Failed to generate the receipt PDF', exception_text(e))

        # Send to each recipient
        success_count = 0
        error_messages = []
        for recipient in recipients:
            try:
                contact = company.contacts.filter(email=recipient).first()

                log_from_email = from_email
                if '<' in from_email and '>' in from_email:
                    log_from_email = from_email.split('<')[1].split('>')[0]

                email_log = EmailLog.objects.create(
                    company=company,
                    contact=contact,
                    email_type='receipt_send',
                    from_email=log_from_email,
                    to_email=recipient,
                    cc_emails=','.join(cc) if cc else '',
                    subject=subject,
                    body_html=body_html,
                    body_text=body,
                    status='pending',
                    invoice=invoice
                )

                tracked_html = self._inject_tracking_pixel(body_html, email_log.tracking_token)

                msg = EmailMultiAlternatives(
                    subject=subject,
                    body=body,
                    from_email=from_email,
                    to=[recipient],
                    cc=cc or [],
                    connection=smtp_connection
                )
                msg.attach_alternative(tracked_html, "text/html")
                msg.attach(pdf_filename, pdf_data, 'application/pdf')
                msg.extra_headers['X-BMAsia-Email-ID'] = f'receipt_{invoice.id}'
                if contact:
                    msg.extra_headers['List-Unsubscribe'] = self._get_unsubscribe_url(contact)

                message_id = assign_message_id(msg, from_email)
                msg.send(fail_silently=False)
                email_log.message_id = message_id
                email_log.mark_as_sent()
                success_count += 1
                logger.info(f"Receipt email sent successfully to {recipient}")

            except Exception as e:
                error_msg = exception_text(e)
                log_caught_exception(f"Failed to send receipt email to {recipient}", e)
                error_messages.append(f"{recipient}: {error_msg}")
                if 'email_log' in locals() and email_log and email_log.status == 'pending':
                    email_log.mark_as_failed(error_msg)

        if success_count > 0:
            invoice.receipt_sent = True
            invoice.save()
            return True, f"Receipt sent successfully to {success_count} recipient(s)"
        else:
            detailed_errors = '; '.join(error_messages) if error_messages else 'Unknown error'
            return False, mail_failure_text(request, 'Failed to send the receipt to any recipient', detailed_errors)

    def send_manual_renewal_reminder(
        self,
        contract_id,
        recipients=None,
        subject=None,
        body=None,
        sender='admin',
        request=None
    ) -> Tuple[bool, str]:
        """
        Send manual renewal reminder
        Blocks if automated reminder was sent within last 24 hours

        Args:
            contract_id: ID of the contract
            recipients: List of email addresses (optional, defaults to company contacts)
            subject: Custom subject line (optional, uses template if not provided)
            body: Custom body text (optional, uses template if not provided)
            sender: Sender key from EMAIL_SENDERS config (legacy, will be replaced by request.user)
            request: HTTP request object (for per-user SMTP authentication)

        Returns:
            Tuple of (success: bool, message: str)
        """
        from django.conf import settings
        from django.core.mail import get_connection

        # Get contract
        try:
            contract = Contract.objects.select_related('company').get(id=contract_id)
        except Contract.DoesNotExist:
            return False, f"Contract with ID {contract_id} not found"

        # Check if automated reminder was sent in last 24 hours
        twenty_four_hours_ago = timezone.now() - timedelta(hours=24)
        recent_auto_reminder = EmailLog.objects.filter(
            contract=contract,
            email_type='renewal',
            created_at__gte=twenty_four_hours_ago
        ).exists()

        if recent_auto_reminder:
            raise ValueError("An automated renewal reminder was sent within the last 24 hours. Please wait before sending a manual reminder.")

        # Get recipients - decision makers first, then other contacts set to receive renewal emails
        if not recipients:
            from crm_app.services.recipients import manual_renewal_recipients, no_recipient_message
            recipients = manual_renewal_recipients(contract.company)
            if not recipients:
                return False, no_recipient_message(contract.company, 'renewal')

        if not recipients:
            return False, "No recipients found for this contract"

        # Get user's SMTP configuration (per-user SMTP)
        smtp_connection = None
        if request and request.user.is_authenticated:
            user_smtp = request.user.get_smtp_config()
            if user_smtp:
                # Use user's own SMTP credentials
                try:
                    smtp_connection = get_connection(
                        host=user_smtp['host'],
                        port=user_smtp['port'],
                        username=user_smtp['email'],
                        password=user_smtp['password'],
                        use_tls=user_smtp['use_tls'],
                    )
                    from_email = user_smtp['email']
                    sender_name = request.user.get_full_name() or request.user.username
                except Exception as e:
                    log_caught_exception("Failed to create user SMTP connection", e)
                    # Fall back to default
                    sender_config = settings.EMAIL_SENDERS.get(sender, settings.EMAIL_SENDERS['admin'])
                    from_email = f"{sender_config['display']} <{sender_config['email']}>"
                    sender_name = sender_config['name']
            else:
                # User has no SMTP configured, use default
                sender_config = settings.EMAIL_SENDERS.get(sender, settings.EMAIL_SENDERS['admin'])
                from_email = f"{sender_config['display']} <{sender_config['email']}>"
                sender_name = sender_config['name']
        else:
            # No authenticated user, use legacy sender config
            sender_config = settings.EMAIL_SENDERS.get(sender, settings.EMAIL_SENDERS['admin'])
            from_email = f"{sender_config['display']} <{sender_config['email']}>"
            sender_name = sender_config['name']

        # Calculate days until expiry
        days_until_expiry = contract.days_until_expiry

        # Prepare context for template
        context = {
            'company_name': contract.company.legal_entity_name or contract.company.name,
            'contact_name': 'Valued Customer',
            'contract': contract,
            'days_until_expiry': days_until_expiry,
            'contract_value': f"{contract.currency} {contract.value:,.2f}",
            'monthly_value': f"{contract.currency} {contract.monthly_value:,.2f}",
            'start_date': contract.start_date.strftime('%B %d, %Y'),
            'end_date': contract.end_date.strftime('%B %d, %Y'),
            'sender_name': sender_name,
            'current_year': datetime.now().year,
        }

        # Use template if subject/body not provided
        if not subject or not body:
            try:
                template = EmailTemplate.objects.get(
                    template_type='renewal_manual',
                    is_active=True
                )
                rendered = template.render(context)
                if not subject:
                    subject = rendered['subject']
                if not body:
                    body = rendered['body_text']
                    body_html = rendered['body_html']
            except EmailTemplate.DoesNotExist:
                # Fallback to default
                if not subject:
                    subject = f"Contract Renewal Reminder - {contract.contract_number}"
                if not body:
                    body = f"Dear {context['contact_name']},\n\nThis is a reminder that your contract {contract.contract_number} will expire on {context['end_date']} ({days_until_expiry} days from now).\n\nContract Value: {context['contract_value']}\n\nPlease contact us to discuss renewal options.\n\nBest regards,\n{context['sender_name']}\nBMAsia Music"
                    body_html = body.replace('\n', '<br/>')
        else:
            body_html = body.replace('\n', '<br/>')

        # Send to each recipient
        success_count = 0
        for recipient in recipients:
            try:
                # Find contact for this email
                contact = contract.company.contacts.filter(email=recipient).first()

                # Create email message
                msg = EmailMultiAlternatives(
                    subject=subject,
                    body=body,
                    from_email=from_email,
                    to=[recipient],
                    connection=smtp_connection
                )

                # Add HTML version
                msg.attach_alternative(body_html, "text/html")

                # Add tracking headers
                msg.extra_headers['X-BMAsia-Email-ID'] = f'renewal_manual_{contract.id}'
                if contact:
                    msg.extra_headers['List-Unsubscribe'] = self._get_unsubscribe_url(contact)

                # Send email
                message_id = assign_message_id(msg, from_email)
                msg.send(fail_silently=False)

                # Determine actual from_email for logging (extract from display format if needed)
                log_from_email = from_email
                if '<' in from_email and '>' in from_email:
                    log_from_email = from_email.split('<')[1].split('>')[0]

                # Log email
                email_log = EmailLog.objects.create(
                    company=contract.company,
                    contact=contact,
                    email_type='renewal',
                    from_email=log_from_email,
                    to_email=recipient,
                    subject=subject,
                    body_html=body_html,
                    body_text=body,
                    status='sent',
                    sent_at=timezone.now(),
                    contract=contract,
                    message_id=message_id,
                )

                success_count += 1
                logger.info(f"Manual renewal reminder sent successfully to {recipient}")

            except Exception as e:
                log_caught_exception(f"Failed to send renewal reminder to {recipient}", e)

        # Update contract reminder tracking
        if success_count > 0:
            contract.renewal_notice_sent = True
            contract.renewal_notice_date = business_today()
            contract.save()

            return True, f"Renewal reminder sent successfully to {success_count} recipient(s)"
        else:
            return False, "Failed to send renewal reminder to any recipients"

    # ============================================================================
    # EMAIL SEQUENCE / DRIP CAMPAIGN METHODS
    # ============================================================================

    def enroll_contact_in_sequence(self, sequence_id, contact_id, company_id=None, notes=''):
        """
        Enroll a contact in an email sequence.

        Args:
            sequence_id: UUID of EmailSequence
            contact_id: UUID of Contact
            company_id: Optional UUID of Company
            notes: Optional enrollment notes

        Returns:
            SequenceEnrollment object

        Raises:
            ValueError: If sequence not active, contact already enrolled, or contact unsubscribed
        """
        # Get sequence
        try:
            sequence = EmailSequence.objects.get(id=sequence_id)
        except EmailSequence.DoesNotExist:
            raise ValueError(f"Email sequence with ID {sequence_id} not found")

        # Validate sequence is active
        if sequence.status != 'active':
            raise ValueError("Sequence is not active")

        # Get contact
        try:
            contact = Contact.objects.get(id=contact_id)
        except Contact.DoesNotExist:
            raise ValueError(f"Contact with ID {contact_id} not found")

        # Check if contact can receive emails
        if not contact.receives_notifications:
            raise ValueError("Contact has unsubscribed from emails")

        # Check if already enrolled
        existing_enrollment = SequenceEnrollment.objects.filter(
            sequence=sequence,
            contact=contact
        ).first()

        if existing_enrollment:
            raise ValueError("Contact already enrolled in this sequence")

        # Get company if provided
        company = None
        if company_id:
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                logger.warning(f"Company with ID {company_id} not found, proceeding without company")

        # Create enrollment
        enrollment = SequenceEnrollment.objects.create(
            sequence=sequence,
            contact=contact,
            company=company,
            notes=notes,
            status='active',
            current_step_number=1,
            started_at=None  # Will be set when first email sends
        )

        # Schedule first step
        self.schedule_step_execution(enrollment, step_number=1)

        logger.info(f"Enrolled {contact.email} in sequence '{sequence.name}' (ID: {sequence.id})")

        return enrollment

    def schedule_step_execution(self, enrollment, step_number):
        """
        Schedule a sequence step for execution.

        Args:
            enrollment: SequenceEnrollment object
            step_number: Which step to schedule (1, 2, 3, etc.)

        Returns:
            SequenceStepExecution object or None if step doesn't exist or was dealt with before
        """
        # Get the step
        try:
            step = SequenceStep.objects.get(
                sequence=enrollment.sequence,
                step_number=step_number,
                is_active=True
            )
        except SequenceStep.DoesNotExist:
            logger.info(f"No active step {step_number} found for sequence {enrollment.sequence.name}")
            return None

        # Calculate scheduled_for time
        if step_number == 1:
            # First step: schedule based on enrollment time
            base_time = enrollment.enrolled_at
        else:
            # Subsequent steps: schedule based on previous step's sent_at time
            previous_execution = SequenceStepExecution.objects.filter(
                enrollment=enrollment,
                step__step_number=step_number - 1,
                status='sent'
            ).first()

            if not previous_execution or not previous_execution.sent_at:
                # Previous step not sent yet, can't schedule this one
                logger.debug(f"Previous step {step_number - 1} not sent yet, cannot schedule step {step_number}")
                return None

            base_time = previous_execution.sent_at

        # Add delay
        scheduled_for = base_time + timedelta(days=step.delay_days)

        # Create execution. There is one per step: a step skipped while the enrollment was
        # stopped is scheduled again once the enrollment is active, any other is left alone.
        execution, created = SequenceStepExecution.objects.get_or_create(
            enrollment=enrollment,
            step=step,
            defaults={'scheduled_for': scheduled_for, 'status': 'scheduled', 'attempt_count': 0},
        )
        if not created:
            if execution.status != 'skipped' or enrollment.status != 'active':
                return execution if execution.status == 'scheduled' else None
            # Only while it is still skipped: somebody else may have scheduled and sent it meanwhile
            revived = SequenceStepExecution.objects.filter(pk=execution.pk, status='skipped').update(
                scheduled_for=scheduled_for, status='scheduled', attempt_count=0, error_message='',
                updated_at=timezone.now())
            execution.refresh_from_db()
            if not revived:
                return execution if execution.status == 'scheduled' else None

        logger.info(f"Scheduled step {step_number} for {enrollment.contact.email} at {scheduled_for}")

        return execution

    def schedule_missing_step(self, enrollment_id):
        """
        After a sent step: schedule the next one, or complete the enrollment when there is none.

        Sends nothing and may be repeated: a step that already exists, in any status, is left alone.
        A stopped enrollment only moves its counter; its next step is scheduled once it is resumed.

        Returns:
            The SequenceStepExecution scheduled now, or None
        """
        with transaction.atomic():
            enrollment = SequenceEnrollment.objects.select_for_update().get(id=enrollment_id)
            executions = SequenceStepExecution.objects.filter(enrollment=enrollment)
            last_sent = executions.filter(status='sent', sent_at__isnull=False).order_by(
                '-step__step_number').select_related('step').first()
            if last_sent is None or enrollment.status not in ('active', 'paused'):
                return None

            next_step_number = last_sent.step.step_number + 1
            next_scheduled = None
            if enrollment.status == 'active' and not executions.filter(
                    step__step_number__gte=next_step_number).exists():
                next_scheduled = self.schedule_step_execution(enrollment, next_step_number)
                if not next_scheduled:
                    enrollment.status = 'completed'
                    enrollment.completed_at = timezone.now()
                    logger.info(f"Enrollment {enrollment.id} completed - no more steps")
            if enrollment.status != 'completed':
                enrollment.current_step_number = next_step_number
            enrollment.started_at = enrollment.started_at or last_sent.sent_at
            enrollment.save(update_fields=['status', 'completed_at', 'current_step_number', 'started_at', 'updated_at'])
            return next_scheduled

    def _schedule_missing_steps(self):
        """Active enrollments whose steps were all sent but whose next one was never scheduled.

        One that is long overdue is scheduled too, but the job does not send it: a person decides.
        """
        from crm_app.cara_ownership import legacy_quarterly_enabled
        waiting = SequenceEnrollment.objects.filter(status='active', step_executions__status='sent').exclude(
            step_executions__status__in=['pending', 'scheduled', 'failed', 'skipped']).distinct()
        if not legacy_quarterly_enabled():
            waiting = waiting.exclude(sequence__sequence_type='auto_quarterly')

        for enrollment in waiting:
            try:
                self.schedule_missing_step(enrollment.id)
            except Exception as e:
                log_caught_exception(f"Failed to schedule the missing step of enrollment {enrollment.id}", e)

    def process_sequence_steps(self, max_emails=100):
        """
        Process pending sequence step executions.
        This method is called by the cron job.

        Args:
            max_emails: Maximum number of emails to send in this run

        Returns:
            dict with stats: {'sent': X, 'failed': Y, 'skipped': Z}
        """
        results = {
            'sent': 0,
            'failed': 0,
            'skipped': 0
        }

        from crm_app.services.sequence_steps import (
            MAY_HAVE_BEEN_SENT, OVERDUE_AFTER, due_steps, interrupted_steps, overdue_steps,
        )
        for execution in interrupted_steps():
            logger.error(f"Sequence step {execution.id} was interrupted while sending and is not sent again on its own: "
                         f"an Admin has to check the email log and release it")
        self._schedule_missing_steps()

        overdue = overdue_steps().count()
        if overdue:
            logger.warning(f"{overdue} sequence steps are more than {OVERDUE_AFTER.days} days overdue and are not "
                           f"sent: a person decides on the Email Automations page")

        # Find pending executions
        pending_executions = due_steps().select_related(
            'enrollment__contact',
            'enrollment__sequence',
            'enrollment__company',
            'step__email_template'
        ).order_by('scheduled_for')[:max_emails]

        logger.info(f"Found {pending_executions.count()} pending sequence step executions")

        for execution in pending_executions:
            enrollment = execution.enrollment
            contact = enrollment.contact

            # Check business hours - skip if outside business hours
            if not self.is_business_hours():
                logger.debug(f"Outside business hours, skipping execution {execution.id}")
                results['skipped'] += 1
                continue

            # Check enrollment status
            if enrollment.status != 'active':
                logger.info(f"Enrollment {enrollment.id} is not active (status: {enrollment.status}), skipping execution")
                self._skip_scheduled_step(execution)
                results['skipped'] += 1
                continue

            # Check contact preferences
            if not contact.receives_notifications:
                logger.info(f"Contact {contact.email} has unsubscribed, marking enrollment as unsubscribed")
                SequenceEnrollment.objects.filter(id=enrollment.id, status='active').update(
                    status='unsubscribed', updated_at=timezone.now())
                self._skip_scheduled_step(execution)
                results['skipped'] += 1
                continue

            # Execute the step
            success = self.execute_sequence_step(execution.id)
            execution.refresh_from_db(fields=['status', 'error_message'])
            if success:
                results['sent'] += 1
            elif execution.error_message == MAY_HAVE_BEEN_SENT:
                results['failed'] += 1
            elif execution.status in ('skipped', 'sent', 'pending'):  # stopped, or another run has it
                results['skipped'] += 1
            else:
                results['failed'] += 1

        logger.info(f"Sequence processing complete: {results}")
        return results

    @staticmethod
    def _skip_scheduled_step(execution):
        """Skip a step of a stopped enrollment, unless it was sent, claimed or resumed since it was read."""
        with transaction.atomic():
            enrollment = SequenceEnrollment.objects.select_for_update().get(id=execution.enrollment_id)
            if enrollment.status != 'active':
                SequenceStepExecution.objects.filter(id=execution.id, status='scheduled').update(
                    status='skipped', updated_at=timezone.now())

    def _claim_sequence_step(self, execution_id):
        """Lock a step and claim it for sending, or None when it must not be sent (now). Needs a transaction."""
        # Always the enrollment first, then its steps: two locks in one order never wait for each other
        enrollment = SequenceEnrollment.objects.select_for_update(of=('self',)).filter(
            step_executions__id=execution_id).first()
        execution = SequenceStepExecution.objects.select_for_update().filter(id=execution_id).first()
        if enrollment is None or execution is None:
            logger.error(f"SequenceStepExecution with ID {execution_id} not found")
            return None
        execution.enrollment = enrollment

        if execution.status != 'scheduled' or execution.enrollment.status != 'active':
            logger.info(f"Execution {execution_id} not sent: step {execution.status}, "
                        f"enrollment {execution.enrollment.status}")
            return None

        # Preserve existing scheduled work without sending or advancing it when
        # Cara owns routine quarterly care. Formal renewal sequences are untouched.
        from crm_app.cara_ownership import legacy_quarterly_enabled
        if (execution.enrollment.sequence.sequence_type == 'auto_quarterly'
                and not legacy_quarterly_enabled()):
            logger.info("CRM quarterly sequence held by dedicated Cara ownership")
            return None

        # The contact may have left or opted out since it was enrolled
        from crm_app.services.recipients import CONTACT_STOPPED, automated_stop_reason
        reason = automated_stop_reason(execution.enrollment.contact)
        if reason:
            execution.status = 'skipped'
            execution.error_message = f'{CONTACT_STOPPED}{reason}'
            execution.save()
            enrollment = execution.enrollment
            enrollment.status = 'paused' if reason == 'inactive' else 'unsubscribed'
            enrollment.save()
            logger.info(f"Enrollment {enrollment.id} stopped: contact {enrollment.contact_id} {reason}")
            return None

        # Claim it, so that nobody else sends it, and increment attempt count
        execution.status = 'pending'
        execution.attempt_count += 1
        execution.error_message = ''
        execution.save()
        return execution

    def execute_sequence_step(self, execution_id):
        """
        Execute a single sequence step (send the email).

        The email goes out once: the step is locked, and only a step that is still
        scheduled in an active enrollment is claimed (status 'pending') and sent. A step
        left 'pending' by a crash, or by a connection lost before the mail server confirmed
        the email, is not sent again on its own, since the email may have left: see
        crm_app/services/sequence_steps.py.

        Args:
            execution_id: UUID of SequenceStepExecution

        Returns:
            bool: True if sent successfully, False otherwise
        """
        with transaction.atomic():
            execution = self._claim_sequence_step(execution_id)
        if execution is None:
            return False

        # Get template, contact, and context
        template = execution.step.email_template
        contact = execution.enrollment.contact
        company = execution.enrollment.company or contact.company

        # Render template with context
        context = {
            'contact': contact,
            'company': company,
            'sequence': execution.enrollment.sequence,
        }

        try:
            rendered = template.render(context)
            subject = rendered['subject']
            html_content = rendered['body_html']
            text_content = rendered['body_text']
        except Exception as e:
            log_caught_exception(f"Failed to render template for execution {execution_id}", e)
            execution.status = 'failed'
            execution.error_message = f"Template rendering error: {exception_text(e)}"
            execution.save()
            return False

        # Send email using existing method
        from crm_app.services.mail_watch import WatchedConnection
        from crm_app.services.sequence_steps import MAY_HAVE_BEEN_SENT
        email_left = False
        watched = None
        try:
            # Determine sender based on sequence type
            sequence_type = execution.enrollment.sequence.sequence_type
            from_email = self._get_sequence_sender(sequence_type)

            # Get SMTP connection for this sender
            watched = WatchedConnection(self._get_smtp_connection_for_sender(from_email))

            success, message = self.send_email(
                to_email=contact.email,
                subject=subject,
                body_html=html_content,
                body_text=text_content,
                from_email=from_email,
                company=company,
                contact=contact,
                email_type='sequence',
                template=template,
                smtp_connection=watched
            )

            if not success:
                raise Exception(message)
            email_left = True
            execution.status = 'sent'
            execution.sent_at = timezone.now()
            execution.save()

            # Link the email log that was just created
            execution.email_log = EmailLog.objects.filter(id=watched.email_log_id).first()
            execution.save()

            # Schedule the next step, or complete the enrollment
            self.schedule_missing_step(execution.enrollment_id)

            logger.info(f"Successfully executed step {execution.step.step_number} for {contact.email}")
            return True

        except Exception as e:
            if email_left:
                # Only the bookkeeping failed: the step stays sent and is never retried. The next run
                # of the job, or "send now", schedules the next step.
                log_caught_exception(f"Step {execution_id} was sent, but its follow-up failed", e)
                SequenceStepExecution.objects.filter(id=execution_id).update(
                    status='sent', sent_at=execution.sent_at)
                return True

            if watched is not None and watched.result != WatchedConnection.NOT_SENT:
                # The step stays claimed for a person to settle. updated_at stays the moment of the claim.
                log_caught_exception(f"Sequence step {execution_id} may have been sent, it is not sent again", e)
                SequenceStepExecution.objects.filter(id=execution_id, status='pending').update(
                    error_message=MAY_HAVE_BEEN_SENT, email_log_id=watched.email_log_id)
                return False

            # Log error
            error_msg = exception_text(e)
            execution.status = 'failed'
            execution.error_message = error_msg
            execution.save()

            log_caught_exception(f"Failed to execute sequence step {execution_id}", e)

            # Retry logic: if attempt_count < 3, reset to 'scheduled' to retry later
            if execution.attempt_count < 3:
                execution.status = 'scheduled'
                execution.save()
                logger.info(f"Execution {execution_id} will be retried (attempt {execution.attempt_count}/3)")
            else:
                logger.warning(f"Execution {execution_id} failed after 3 attempts, giving up")

            return False

    @transaction.atomic
    def unenroll_contact(self, enrollment_id, reason='manual'):
        """
        Unenroll a contact from a sequence.

        Args:
            enrollment_id: UUID of SequenceEnrollment
            reason: 'manual', 'unsubscribed', 'completed', etc.

        Returns:
            bool: True if unenrolled successfully
        """
        # Get enrollment
        try:
            enrollment = SequenceEnrollment.objects.select_for_update().get(id=enrollment_id)
        except SequenceEnrollment.DoesNotExist:
            logger.error(f"SequenceEnrollment with ID {enrollment_id} not found")
            return False

        # Update enrollment status
        if reason == 'manual':
            enrollment.status = 'paused'
        else:
            enrollment.status = reason

        # Cancel pending executions
        cancelled_count = SequenceStepExecution.objects.filter(
            enrollment=enrollment,
            status='scheduled'
        ).update(status='skipped')

        # Add notes
        timestamp = timezone.now().strftime('%Y-%m-%d %H:%M:%S')
        enrollment.notes += f"\nUnenrolled on {timestamp}: {reason}"
        enrollment.save()

        logger.info(f"Unenrolled contact {enrollment.contact.email} from sequence {enrollment.sequence.name} (reason: {reason}). Cancelled {cancelled_count} pending steps.")

        return True


# Create singleton instance
email_service = EmailService()
