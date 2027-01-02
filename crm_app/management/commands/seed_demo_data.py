"""Fill a LOCAL demo database with invented companies, contracts, tickets and so on.

Refuses to run unless the process uses ``bmasia_crm.demo_settings`` and a SQLite file in the
demo folder. Every name, address and price here is made up. See docs/local-demo.md.
"""
import os
import random
import secrets
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone
from django.utils.text import slugify

from crm_app import models as m

TH = 'BMAsia (Thailand) Co., Ltd.'
HK = 'BMAsia Limited'
ROLES = [('admin', 'Admin', 'Alex', 'Demo'), ('sales', 'Sales', 'Sam', 'Seller'), ('finance', 'Finance', 'Fern', 'Ledger'),
         ('tech', 'Tech', 'Taylor', 'Cable'), ('music', 'Music', 'Morgan', 'Tune')]

# Names that stress the layout: long, Thai, Chinese, punctuation.
SPECIAL = [
    ('Lumen Bay Resort & Spa', 'Hotels', 'Thailand', 'Phuket', 'soundtrack', 6),
    ('โรงแรมสวนจันทร์ริมน้ำ', 'Hotels', 'Thailand', 'เชียงใหม่', 'beatbreeze', 4),
    ('ร้านกาแฟเมฆหมอก (Mek Mok Coffee)', 'Cafes', 'Thailand', 'กรุงเทพฯ', 'beatbreeze', 9),
    ('海風酒店集團', 'Hotels', 'Hong Kong', '九龍', 'soundtrack', 12),
    ('金橋茶餐廳 Golden Footbridge Café', 'Restaurants', 'Hong Kong', '香港', 'beatbreeze', 3),
    ('The Very Long And Rather Ceremonious Riverside Heritage Hotel, Residences & Convention Centre Bangkok',
     'Hotels', 'Thailand', 'Bangkok', 'mixed', 48),
    ('Atlas Fitness Clubs', 'Gyms', 'Philippines', 'Manila', 'mixed', 15),
    ('Harbourline Fashion Group', 'Retail Fashion', 'Hong Kong', 'Hong Kong', 'soundtrack', 24),
    ("O'Dell & Sons “Smokehouse”", 'Restaurants', 'Singapore', 'Singapore', 'beatbreeze', 2),
    ('Quiet Company With No Records', 'Other', 'Thailand', 'Bangkok', '', 0),
]
FIRST_WORDS = ['Amber', 'Bamboo', 'Cedar', 'Coral', 'Driftwood', 'Ember', 'Fern', 'Ginger', 'Heron', 'Indigo', 'Jasmine',
               'Kite', 'Lantern', 'Mango', 'Nimbus', 'Opal', 'Palm', 'Quartz', 'Ripple', 'Saffron', 'Tamarind',
               'Umber', 'Velvet', 'Willow', 'Zephyr']
SECOND_WORDS = [('Bay Resort', 'Hotels'), ('Grand Hotel', 'Hotels'), ('Bistro', 'Restaurants'), ('Rooftop Bar', 'Bars'),
                ('Kitchens', 'Quick Service Restaurants'), ('Fashion House', 'Retail Fashion'), ('Market Hall', 'Retail Food'),
                ('Plaza', 'Malls'), ('Tower Offices', 'Offices'), ('Wellness Spa', 'Spas'), ('Coffee Bar', 'Cafes'),
                ('Fitness', 'Gyms'), ('Hair Studio', 'Salons'), ('Family Park', 'Fun Parks')]
PLACES = [('Thailand', 'Bangkok'), ('Thailand', 'Phuket'), ('Thailand', 'Chiang Mai'), ('Thailand', 'Hua Hin'),
          ('Hong Kong', 'Hong Kong'), ('Hong Kong', 'Kowloon'), ('Singapore', 'Singapore'), ('Vietnam', 'Da Nang'),
          ('Malaysia', 'Kuala Lumpur'), ('Indonesia', 'Bali')]
PEOPLE = ['Anna Archer', 'Ben Bennett', 'Chai Duangjai', 'Dara Evans', 'สมชาย ใจดี', '陳大文', 'Grace Fong', 'Hiro Ito',
          'Kanya Kittisak', 'Leo Lim', 'Mai Nguyen', 'Niran Ong', 'พิมพ์ชนก ศรีสุข', 'Rosa Santos', 'Tara Tan',
          'Maximiliana von Hohenstein-Wattanapanichkul']
TITLES = ['General Manager', 'Director of Marketing', 'IT Manager', 'Finance Manager', 'Operations Manager', '']
ZONE_NAMES = ['Lobby', 'Restaurant', 'Pool Bar', 'Spa', 'Gym', 'Ballroom', 'ห้องอาหารริมสระ', 'Rooftop']

# The clients for a training session (--training). Each has a term that ends this month and its renewal in one state:
# (name, industry, city, product, zones, price per zone, day the term ends, state of the renewal).
TRAINING = [
    ('Moonfish Hotel (Practice)', 'Hotels', 'Bangkok', 'soundtrack', 4, 15600, 24, 'not started'),
    ('Paper Kite Cafe (Practice)', 'Cafes', 'Chiang Mai', 'beatbreeze', 2, 12000, 26, 'not started'),
    ('Tin Drum Kitchen (Practice)', 'Restaurants', 'Hong Kong', 'soundtrack', 3, 420, 28, 'not started'),
    ('Blue Umbrella Resort (Practice)', 'Hotels', 'Phuket', 'soundtrack', 6, 15600, 20, 'drafted'),
    ('Silver Spoon Bistro (Practice)', 'Restaurants', 'Bangkok', 'beatbreeze', 2, 12000, 18, 'sent'),
    ('Night Kite Gym (Practice)', 'Gyms', 'Bangkok', 'soundtrack', 3, 15600, 15, 'signed'),
    ('Glass Garden Spa (Practice)', 'Spas', 'Hua Hin', 'beatbreeze', 2, 12000, 14, 'invoiced'),
    ('Copper Kettle Hotel (Practice)', 'Hotels', 'Phuket', 'soundtrack', 5, 15600, 12, 'overdue'),
    ('Velvet Owl Bar (Practice)', 'Bars', 'Bangkok', 'beatbreeze', 1, 18000, 10, 'paid'),
    ('Red Lantern Mall (Practice)', 'Malls', 'Bangkok', 'soundtrack', 4, 15600, 16, 'cancelled'),
]


def refuse_unless_local():
    """Only a demo_settings process with its own SQLite file may be filled."""
    if not getattr(settings, 'LOCAL_DEMO', False):
        raise CommandError('Refused: run this with DJANGO_SETTINGS_MODULE=bmasia_crm.demo_settings.')
    name = str(connection.settings_dict.get('NAME') or '')
    demo_dir = Path(getattr(settings, 'DEMO_DIR', '/nonexistent')).resolve()
    if connection.vendor != 'sqlite' or demo_dir not in Path(name).resolve().parents:
        raise CommandError('Refused: the database is not the SQLite file in the local demo folder.')


class Command(BaseCommand):
    help = 'Create the local demo database and fill it with invented data. Refuses any other database.'

    def add_arguments(self, parser):
        parser.add_argument('--companies', type=int, default=300)
        parser.add_argument('--training', action='store_true',
                            help='Add the practice clients: terms that end this month, with renewals in every state.')

    def handle(self, *args, **options):
        refuse_unless_local()
        call_command('migrate', run_syncdb=True, interactive=False, verbosity=0)
        if m.Company.objects.exists():
            raise CommandError('The demo database already has companies. Delete its folder to start again.')
        self.rng = random.Random(7)
        self.today = timezone.localdate()
        self.for_training = options['training']
        with transaction.atomic():
            self.users()
            self.companies(max(options['companies'], len(SPECIAL)))
            self.commercial()
            self.support()
            self.knowledge()
            self.marketing()
            self.review_queue()
            if self.for_training:
                self.training()
        self.stdout.write(self.style.SUCCESS(
            f'{m.Company.objects.count()} companies, {m.Contract.objects.count()} contracts, '
            f'{m.Zone.objects.count()} zones. Sign-ins: {settings.DEMO_DIR / "logins.txt"}'))

    # -- helpers ---------------------------------------------------------------------------
    def at(self, days, hour=10):
        """A time of day `days` from today, in the business time zone."""
        return timezone.make_aware(datetime.combine(self.today + timedelta(days=days), time(hour)))

    # -- people and companies --------------------------------------------------------------
    def users(self):
        # The practice copy keeps one password across resets; otherwise a new one is made up each time.
        password = os.environ.get('CRM_DEMO_PASSWORD') or secrets.token_urlsafe(12)
        self.by_role = {}
        for key, role, first, last in ROLES:
            user = m.User(username=f'demo.{key}', role=role, first_name=first, last_name=last,
                          email=f'demo.{key}@example.com', is_staff=role == 'Admin', is_superuser=role == 'Admin')
            user.set_password(password)
            user.save()
            self.by_role[role] = user
        path = settings.DEMO_DIR / 'logins.txt'
        path.write_text(f'password={password}\n' + ''.join(f'{r[1]}=demo.{r[0]}\n' for r in ROLES))
        path.chmod(0o600)

    def companies(self, count):
        rng = self.rng
        rows, seen = list(SPECIAL), {row[0] for row in SPECIAL}
        while len(rows) < count:
            word, industry = rng.choice(SECOND_WORDS)
            country, city = rng.choice(PLACES)
            name = f'{rng.choice(FIRST_WORDS)} {word} {city}'
            if name in seen:
                name = f'{name} {len(rows)}'
            seen.add(name)
            rows.append((name, industry, country, city, rng.choice(['soundtrack', 'beatbreeze']), rng.randint(1, 20)))
        self.all = []
        for i, (name, industry, country, city, product, zones) in enumerate(rows):
            company = m.Company.objects.create(
                name=name, industry=industry, country=country, city=city, contracted_product=product,
                contracted_zone_count=zones or None, music_zone_count=zones, location_count=max(1, zones // 4),
                billing_entity=TH if country == 'Thailand' else HK, address_line1=f'{i + 1} Example Road',
                legal_entity_name=f'{name[:200]} Co., Ltd.' if i % 3 == 0 else '', tax_id=f'0000000{i:06d}' if i % 4 == 0 else '',
                phone=f'+66 2 000 {i:04d}', email=f'info{i}@example.com', website=f'https://venue{i}.example.com',
                it_notes='Player PC is in the back office. Ask for the duty manager.' if i % 5 == 0 else '')
            self.all.append(company)
            if name.startswith('Quiet Company'):
                continue
            for k in range(1 if i % 6 == 0 else 2):
                m.Contact.objects.create(
                    company=company, name=PEOPLE[(i + k * 5) % len(PEOPLE)], email=f'contact{i}.{k}@example.com',
                    title=rng.choice(TITLES), phone=f'+6680000{i:04d}', is_primary=k == 0,
                    contact_type=['Primary', 'Billing'][k], preferred_language='th' if i % 4 == 0 else 'en')
        self.busy = [c for c in self.all if not c.name.startswith('Quiet Company')]

    # -- opportunities, quotes, contracts, invoices, tasks ---------------------------------
    def commercial(self):
        rng, today = self.rng, self.today
        staff = [self.by_role['Admin'], self.by_role['Sales']]
        statuses = ['Active'] * 6 + ['Draft', 'Sent', 'Expired', 'Cancelled']
        for i, company in enumerate(self.busy):
            thai = company.billing_entity == TH
            currency, region = ('THB', 'TH') if thai else ('USD', 'HK')
            zones = company.music_zone_count
            contact = company.contacts.first()
            product = 'Beat Breeze' if company.contracted_product == 'beatbreeze' else 'Soundtrack Your Brand'
            platform = 'beatbreeze' if product == 'Beat Breeze' else 'soundtrack'
            zone_rows = [m.Zone.objects.create(
                company=company, name=ZONE_NAMES[k], platform=platform,
                status=rng.choice(['online', 'online', 'offline', 'no_device', 'pending']),
                device_name=f'PLAYER-{i:03d}-{k}' if k % 2 else '', last_seen_online=self.at(-k))
                for k in range(min(zones, 4))]

            start = today - timedelta(days=rng.randint(20, 350))
            rate = Decimal(rng.choice([12000, 15600, 18000]) if thai else rng.choice([360, 420, 590]))
            status = 'Active' if i < 8 else statuses[i % len(statuses)]
            if status == 'Expired':
                start -= timedelta(days=365)
            end = start + timedelta(days=364)
            if self.for_training and (end.year, end.month) == (today.year, today.month):
                start += timedelta(days=45)  # keep this month's renewal list to the practice clients
            contract = m.Contract.objects.create(
                company=company, contract_number=f'{region}-CT{start:%y}9{i:03d}', status=status, start_date=start,
                end_date=start + timedelta(days=364), value=rate * zones, currency=currency,
                billing_entity=company.billing_entity, tax_rate=Decimal('7.00') if thai else Decimal('0'),
                service_type='beat_breeze_yearly' if platform == 'beatbreeze' else 'soundtrack_unlimited_yearly',
                lifecycle_type=rng.choice(['new', 'renewal']), payment_terms='Net 30',
                customer_contact_name=contact.name, customer_contact_email=contact.email)
            m.ContractLineItem.objects.create(contract=contract, product_service=product, description='12 months',
                                              quantity=zones, unit_price=rate, line_total=rate * zones,
                                              tax_rate=Decimal('7.00') if thai else Decimal('0'))
            if company.name.startswith('Lumen Bay'):  # a product only offered in Thailand
                m.ContractLineItem.objects.create(contract=contract, product_service='Windows Mini PC',
                                                  description='Player for the lobby', quantity=1,
                                                  unit_price=Decimal('9500'), line_total=Decimal('9500'),
                                                  tax_rate=Decimal('7.00'))
                contract.value += Decimal('9500')
                contract.save()
            for k, zone in enumerate(zone_rows):
                m.ContractServiceLocation.objects.create(contract=contract, location_name=zone.name,
                                                         platform=platform, sort_order=k)
                if status == 'Active':
                    m.ContractZone.objects.create(contract=contract, zone=zone, start_date=start, is_active=True)

            if i % 3 == 0:
                stage = ['Contacted', 'Quotation Sent', 'Contract Sent', 'Won', 'Lost'][(i // 3) % 5]
                opportunity = m.Opportunity.objects.create(
                    company=company, name=f'{company.name[:60]} extra zones', stage=stage, expected_value=rate * 3,
                    probability=rng.choice([20, 40, 60, 80]), owner=staff[i % 2], service_type=platform,
                    lead_source='Referral', expected_close_date=today + timedelta(days=rng.randint(-20, 90)),
                    follow_up_date=today + timedelta(days=rng.randint(-10, 30)))
                m.OpportunityActivity.objects.create(opportunity=opportunity, user=staff[0], contact=contact,
                                                     activity_type='Call', subject='First call',
                                                     description='Talked about zones and opening hours.')
                quote = m.Quote.objects.create(
                    company=company, contact=contact, opportunity=opportunity, quote_number=f'{region}-QT269{i:03d}',
                    status=['Draft', 'Sent', 'Accepted', 'Rejected', 'Expired'][(i // 3) % 5], currency=currency,
                    billing_entity=company.billing_entity, created_by=staff[0],
                    valid_from=today - timedelta(days=10), valid_until=today + timedelta(days=20),
                    tax_amount=(rate * 3 * Decimal('0.07')).quantize(Decimal('0.01')) if thai else Decimal('0'))
                m.QuoteLineItem.objects.create(quote=quote, product_service=product, description='12 months',
                                               quantity=3, unit_price=rate, line_total=rate * 3,
                                               tax_rate=Decimal('7.00') if thai else Decimal('0'))
            if i % 4 == 0:
                issue = today - timedelta(days=rng.randint(3, 80))
                net = rate * zones
                tax = (net * Decimal('0.07')).quantize(Decimal('0.01')) if thai else Decimal('0')
                invoice_status = ['Paid', 'Sent', 'Overdue', 'Draft'][(i // 4) % 4]
                invoice = m.Invoice.objects.create(
                    company=company, contract=contract, invoice_number=f'{region}-IV269{i:03d}', status=invoice_status,
                    issue_date=issue, due_date=issue + timedelta(days=30), amount=net, tax_amount=tax,
                    total_amount=net + tax, currency=currency, billing_entity=company.billing_entity,
                    paid_date=issue + timedelta(days=12) if invoice_status == 'Paid' else None)
                m.InvoiceLineItem.objects.create(invoice=invoice, product_service=product, description='12 months',
                                                 quantity=zones, unit_price=rate, line_total=net,
                                                 tax_rate=Decimal('7.00') if thai else Decimal('0'))
            if i % 2 == 0:
                m.Task.objects.create(
                    company=company, related_contact=contact, created_by=staff[0],
                    title=['Call about the renewal', 'Send the updated quote', 'โทรหาลูกค้าเรื่องสัญญา',
                           'Check why the pool bar player went offline after the network change at the weekend'][(i // 2) % 4],
                    assigned_to=list(self.by_role.values())[i % 5] if i % 14 else None,
                    priority=['Low', 'Medium', 'High', 'Urgent'][(i // 2) % 4], due_date=self.at(rng.randint(-8, 20)),
                    status=['To Do', 'In Progress', 'Done', 'On Hold'][(i // 2) % 4], task_type='Call')
            m.Note.objects.create(company=company, author=staff[0], text='Prefers contact by email.') if i % 7 == 0 else None

    # -- tickets and site details ----------------------------------------------------------
    def support(self):
        tech = self.by_role['Tech']
        for i, company in enumerate(self.busy[:90]):
            zone = company.zones.first()
            status = ['new', 'assigned', 'in_progress', 'pending', 'resolved', 'closed'][i % 6]
            ticket = m.Ticket.objects.create(
                ticket_number='' if i else 'T-DEMO-0001', company=company, contact=company.contacts.first(), zone=zone,
                subject=['Music stopped in one zone', 'เพลงไม่เล่นที่ล็อบบี้', '酒廊音樂音量太小',
                         'Please add an evening playlist for the restaurant and lower the volume after ten'][i % 4],
                description='The player shows offline since this morning.\n\nRestarting it did not help.',
                status=status, priority=['low', 'medium', 'high', 'urgent'][i % 4], created_by=tech,
                category=['technical', 'zone_config', 'billing', 'general'][i % 4],
                assigned_to=None if status == 'new' else tech, due_date=self.at(i % 9 - 4))
            if i % 2:
                m.TicketComment.objects.create(ticket=ticket, author=tech, text='Asked the site to restart the player.')
                m.TicketComment.objects.create(ticket=ticket, author=tech, text='Router was replaced.', is_internal=True)
            if i < 60:
                m.ClientTechDetail.objects.create(
                    company=company, zone=zone, outlet_name=zone.name if zone else 'Main outlet',
                    platform_type=zone.platform if zone else '', anydesk_id=f'000 000 {i:03d}', pc_name=f'PLAYER-{i:03d}',
                    operating_system='Windows 11', ram='8GB', install_date=self.today - timedelta(days=400 + i),
                    commencement_date=self.today - timedelta(days=390 + i),
                    expiry_date=self.today + timedelta(days=i * 5 - 60), comments='Volume limiter fitted.')

    def knowledge(self):
        author = self.by_role['Tech']
        tag = m.KBTag.objects.create(name='Player', slug='player')
        for n, name in enumerate(['Getting started', 'Troubleshooting', 'Billing']):
            category = m.KBCategory.objects.create(name=name, slug=slugify(name), display_order=n,
                                                   description=f'Articles about {name.lower()}.')
            for k in range(5):
                title = f'{name}: ' + ['pair a player', 'change the volume', 'เปลี่ยนเพลย์ลิสต์', 'read a status light',
                                       'move a player to another room without losing its schedule'][k]
                article = m.KBArticle.objects.create(
                    title=title, slug=f'demo-{n}-{k}', article_number=f'KB-D{n}{k}', category=category, author=author,
                    content='<h2>Steps</h2><ol><li>Open the menu.</li><li>Choose the zone.</li></ol><p>Done.</p>',
                    excerpt='A short guide.', status='draft' if k == 4 else 'published', featured=k == 0,
                    visibility='public' if k % 2 else 'internal', published_at=None if k == 4 else self.at(-k - 1),
                    view_count=k * 7)
                article.tags.add(tag)

    # -- marketing pages -------------------------------------------------------------------
    def marketing(self):
        admin = self.by_role['Admin']
        contacts = list(m.Contact.objects.all()[:12])
        templates = []
        for key, name, subject in [('renewal_30_days', '30-day renewal reminder', 'Your music service ends soon'),
                                   ('quarterly_checkin', 'Quarterly check-in', 'How is the music at {{company_name}}?'),
                                   ('seasonal_songkran', 'Songkran', 'สุขสันต์วันสงกรานต์')]:
            templates.append(m.EmailTemplate.objects.create(
                name=name, template_type=key, subject=subject, body_text='Hello {{contact_name}},\n\nThank you.',
                body_html='<p>Hello {{contact_name}},</p><p>Thank you.</p>', is_active=key != 'seasonal_songkran'))
        for n, (name, status) in enumerate([('Songkran music 2027', 'draft'), ('Year-end thanks', 'sent'),
                                            ('Spring playlists for hotels, resorts and serviced residences', 'scheduled')]):
            campaign = m.EmailCampaign.objects.create(
                name=name, campaign_type='seasonal', status=status, subject='Music for the season', template=templates[2],
                audience_count=len(contacts), scheduled_send_date=self.at(20) if status == 'scheduled' else None,
                actual_send_date=self.at(-9) if status == 'sent' else None, total_sent=12 if status == 'sent' else 0,
                total_delivered=11 if status == 'sent' else 0, total_opened=6 if status == 'sent' else 0)
            for contact in contacts:
                m.CampaignRecipient.objects.create(campaign=campaign, contact=contact)
        for name, kind in [('Renewal reminders', 'auto_renewal'), ('New customer welcome', 'manual')]:
            sequence = m.EmailSequence.objects.create(name=name, sequence_type=kind, created_by=admin,
                                                      status='paused', description='Two emails, one week apart.')
            steps = [m.SequenceStep.objects.create(sequence=sequence, step_number=k + 1, name=f'Email {k + 1}',
                                                   email_template=templates[k], delay_days=k * 7) for k in range(2)]
            for contact in contacts[:5]:
                enrollment = m.SequenceEnrollment.objects.create(sequence=sequence, contact=contact,
                                                                 company=contact.company, status='paused')
                m.SequenceStepExecution.objects.create(enrollment=enrollment, step=steps[0], scheduled_for=self.at(30))
        segment = m.CustomerSegment.objects.create(name='Hotels in Thailand', segment_type='static', created_by=admin,
                                                   description='Picked by hand.', member_count=5)
        segment.static_contacts.set(contacts[:5])
        prospects = m.ProspectSequence.objects.create(name='New enquiry follow-up', is_active=False)
        step = m.ProspectSequenceStep.objects.create(sequence=prospects, step_number=1, delay_days=2, action_type='ai_email')
        for opportunity in m.Opportunity.objects.exclude(stage__in=['Won', 'Lost'])[:4]:
            enrollment = m.ProspectEnrollment.objects.create(
                sequence=prospects, opportunity=opportunity, contact=opportunity.company.contacts.first(), status='paused')
            execution = m.ProspectStepExecution.objects.create(enrollment=enrollment, step=step, scheduled_for=self.at(1))
            m.AIEmailDraft.objects.create(execution=execution, subject='Music for your new rooms',
                                          body_html='<p>Hello,</p><p>Shall we talk next week?</p>', expires_at=self.at(3))
        for kind, day in [('auto_seasonal_cny', date(self.today.year + 1, 2, 6)),
                          ('auto_seasonal_loy_krathong', date(self.today.year + 1, 11, 13))]:
            m.SeasonalTriggerDate.objects.create(holiday_type=kind, year=day.year, holiday_date=day,
                                                 trigger_date=day - timedelta(days=21))
        m.ContractTemplate.objects.create(name='Standard introduction', template_type='preamble',
                                          content='Agreement between BMAsia and {{company_name}}.')
        for company in self.busy[10:14]:
            m.WinBackCandidate.objects.create(company=company, contact=company.contacts.first(), zones=4, currency='THB',
                                              product='beatbreeze', churned_on=self.today - timedelta(days=90),
                                              annual_value=Decimal('48000'), status='identified')
        for n in range(6):
            m.ResearchLead.objects.create(
                venue_name=f'Invented New Hotel {n + 1}', segment='hotel', country='Thailand', city='Krabi', score=90 - n * 8,
                signal='A new hotel is due to open.', opening_timeframe='Q2 2027', estimated_zones=5,
                source_urls=['https://news.example.com/item'], dedupe_key=f'invented-{n}')

    def review_queue(self):
        from agent_inbox.models import ChangeProposal
        for n, company in enumerate(self.busy[:3]):
            ChangeProposal.objects.create(
                company=company, target_collection='company', target_id=str(company.pk), kind='field_update',
                patch={'phone': f'+66 2 111 000{n}'}, proposer=self.by_role['Admin'], proposer_username='demo.agent',
                proposer_kind='agent', proposed_via='rest', fingerprint=f'demo-{n}', expires_at=self.at(30))

    # -- training --------------------------------------------------------------------------
    def training(self):
        """Practice clients with a term that ends this month and a renewal in every state."""
        for n, (name, industry, city, platform, zones, price, end_day, state) in enumerate(TRAINING):
            hong_kong = city == 'Hong Kong'
            entity, currency, region = (HK, 'USD', 'HK') if hong_kong else (TH, 'THB', 'TH')
            self.terms = {'currency': currency, 'billing_entity': entity, 'tax_rate': Decimal('0' if hong_kong else '7')}
            self.product = 'Beat Breeze' if platform == 'beatbreeze' else 'Soundtrack Your Brand'
            company = m.Company.objects.create(
                name=name, industry=industry, country='Hong Kong' if hong_kong else 'Thailand', city=city,
                contracted_product=platform, contracted_zone_count=zones, music_zone_count=zones, location_count=1,
                billing_entity=entity, address_line1=f'{n + 1} Practice Road', phone=f'+66 2 999 {n:04d}',
                email=f'practice{n}@example.com')
            self.contact = m.Contact.objects.create(
                company=company, name=PEOPLE[n % 4], email=f'practice.contact{n}@example.com', title='General Manager',
                is_primary=True, contact_type='Primary', preferred_language='en')
            zone_rows = [m.Zone.objects.create(
                company=company, name=ZONE_NAMES[k], platform=platform, status='offline' if n == 0 and k == 2 else 'online',
                device_name=f'PRACTICE-{n}-{k}', last_seen_online=self.at(-1)) for k in range(zones)]

            end = self.today.replace(day=end_day)
            start = end.replace(year=end.year - 1) + timedelta(days=1)
            old = self.term(company, zone_rows, start, end, price, contract_number=f'{region}-CT{start:%y}8{n:02d}',
                            status={'cancelled': 'Cancelled'}.get(state, 'Active'), lifecycle_type='new')
            if state in ('not started', 'cancelled'):
                continue
            renewal_status = {'drafted': 'Draft', 'sent': 'Sent'}.get(state, 'Active')
            sent = self.today - timedelta(days=9)
            renewal = self.term(
                company, zone_rows, end + timedelta(days=1), end.replace(year=end.year + 1), price, status=renewal_status,
                lifecycle_type='renewal', renewed_from=old, sent_date=None if state == 'drafted' else sent,
                signed_date=self.today - timedelta(days=3) if renewal_status == 'Active' else None)
            if renewal_status == 'Active':
                old.status = 'Renewed'
                old.save()
                old.contract_zones.update(is_active=False, end_date=end)
                self.invoice(renewal, f'{region}-IV{self.today:%y}8{n:02d}', state)
        self.training_extras()

    def term(self, company, zone_rows, start, end, price, **extra):
        value = Decimal(price) * len(zone_rows)
        platform = zone_rows[0].platform
        contract = m.Contract.objects.create(
            company=company, start_date=start, end_date=end, value=value, payment_terms='Net 30',
            service_type='beat_breeze_yearly' if platform == 'beatbreeze' else 'soundtrack_unlimited_yearly',
            customer_contact_name=self.contact.name, customer_contact_email=self.contact.email, **self.terms, **extra)
        m.ContractLineItem.objects.create(
            contract=contract, product_service=self.product, description='12 months', quantity=len(zone_rows),
            unit_price=Decimal(price), line_total=value, tax_rate=self.terms['tax_rate'])
        for k, zone in enumerate(zone_rows):
            m.ContractServiceLocation.objects.create(contract=contract, location_name=zone.name, platform=platform, sort_order=k)
            if contract.status in ('Active', 'Cancelled'):
                m.ContractZone.objects.create(contract=contract, zone=zone, start_date=start,
                                              is_active=contract.status == 'Active')
        return contract

    def invoice(self, contract, number, state):
        status = {'signed': 'Draft', 'invoiced': 'Sent', 'overdue': 'Overdue', 'paid': 'Paid'}[state]
        issue = self.today - timedelta(days=40 if state == 'overdue' else 6)
        net, line = contract.value, contract.line_items.get()
        tax = (net * contract.tax_rate / 100).quantize(Decimal('0.01'))
        invoice = m.Invoice.objects.create(
            company=contract.company, contract=contract, invoice_number=number, status=status, issue_date=issue,
            due_date=issue + timedelta(days=30), amount=net, tax_amount=tax, total_amount=net + tax,
            currency=contract.currency, billing_entity=contract.billing_entity,
            paid_date=self.today - timedelta(days=1) if status == 'Paid' else None)
        m.InvoiceLineItem.objects.create(
            invoice=invoice, product_service=line.product_service, description=line.description, quantity=line.quantity,
            unit_price=line.unit_price, line_total=net, tax_rate=contract.tax_rate)

    def training_extras(self):
        """An open technical case, an open deal and a follow-up task on the practice clients."""
        hotel = m.Company.objects.get(name=TRAINING[0][0])
        sales, tech = self.by_role['Sales'], self.by_role['Tech']
        m.Ticket.objects.create(
            company=hotel, contact=hotel.contacts.first(), zone=hotel.zones.get(status='offline'), status='assigned',
            subject='No music at the pool bar', description='The pool bar player shows offline since this morning.',
            priority='high', category='technical', created_by=sales, assigned_to=tech, due_date=self.at(1))
        for company_name, stage, value in [(TRAINING[0][0], 'Quotation Sent', 31200), (TRAINING[1][0], 'Contacted', 12000)]:
            company = m.Company.objects.get(name=company_name)
            m.Opportunity.objects.create(
                company=company, name=f'{company_name}: extra zones', stage=stage, expected_value=Decimal(value), probability=50,
                owner=sales, service_type=company.contracted_product, lead_source='Referral',
                expected_close_date=self.today + timedelta(days=30), follow_up_date=self.today + timedelta(days=3))
        bistro = m.Company.objects.get(name=TRAINING[4][0])
        m.Task.objects.create(
            company=bistro, related_contact=bistro.contacts.first(), created_by=sales, assigned_to=sales, task_type='Call',
            title='Ask if the renewal contract arrived', priority='High', due_date=self.at(1), status='To Do')
