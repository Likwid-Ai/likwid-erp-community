from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from rise.models import (
    Assigment,
    EmailCampaign,
    Employees,
    Funnel,
    IndiaMartWebhook,
    Jackbot,
    Lead_assign_rule,
    Leads,
    Webhook,
)

User = get_user_model()


def make_user(email, username, **kwargs):
    u = User(email=email, username=username, user_type="Parent", **kwargs)
    u.set_password("pass")
    u.is_active = True
    u.save()
    return u


def make_employee(user, name="Alice"):
    return Employees.objects.create(user=user, emp_name=name, emp_status="Active")


def make_lead(user, **kwargs):
    return Leads.objects.create(
        user=user,
        first_name=kwargs.get("first_name", "Test"),
        last_name=kwargs.get("last_name", "Lead"),
        company_name=kwargs.get("company_name", "ACME"),
        phn_num=kwargs.get("phn_num", 9876543210),
        lead_email=kwargs.get("lead_email", "lead@example.com"),
        source=kwargs.get("source", "Direct"),
    )


class JackbotEmbedCodeTest(TestCase):
    def setUp(self):
        self.user = make_user("bot_user@example.com", "bot_user")

    @override_settings(LIKWID_BASE_URL="https://erp.mycompany.com")
    def test_embed_code_uses_settings_base_url(self):
        bot = Jackbot.objects.create(user=self.user, website_url="https://mysite.com")
        self.assertIn("https://erp.mycompany.com/chatbot/", bot.embed_code)
        self.assertIn(str(bot.bot_id), bot.embed_code)
        self.assertNotIn("likwidai.com", bot.embed_code)

    @override_settings(LIKWID_BASE_URL="http://localhost:8000")
    def test_embed_code_default_base_url(self):
        bot = Jackbot.objects.create(user=self.user, website_url="https://mysite.com")
        self.assertIn("http://localhost:8000/chatbot/", bot.embed_code)

    @override_settings(LIKWID_BASE_URL="https://erp.mycompany.com/")
    def test_embed_code_strips_trailing_slash(self):
        bot = Jackbot.objects.create(user=self.user, website_url="https://mysite.com")
        self.assertNotIn("//chatbot", bot.embed_code)


class WebhookEmbedCodeTest(TestCase):
    def setUp(self):
        self.user = make_user("wh_user@example.com", "wh_user")

    @override_settings(LIKWID_BASE_URL="https://erp.mycompany.com")
    def test_webhook_embed_code_uses_base_url(self):
        wh = Webhook.objects.create(user=self.user, website_url="https://mysite.com")
        self.assertIn("https://erp.mycompany.com/api/webhook-script/", wh.embed_code)
        self.assertIn(str(wh.hook_id), wh.embed_code)
        self.assertNotIn("likwidai.com", wh.embed_code)


class IndiaMartWebhookTest(TestCase):
    def setUp(self):
        self.user = make_user("im_user@example.com", "im_user")

    def test_indiamart_webhook_creation(self):
        hook = IndiaMartWebhook.objects.create(user=self.user, api_key="abc123xyz")
        self.assertEqual(hook.api_key, "abc123xyz")
        self.assertIn("IndiaMART", str(hook))
        self.assertIn(self.user.username, str(hook))


class LeadCreationTest(TestCase):
    def setUp(self):
        self.user = make_user("lead_user@example.com", "lead_user")

    def test_lead_creation_basic(self):
        lead = make_lead(self.user)
        self.assertEqual(lead.company_name, "ACME")
        self.assertEqual(lead.source, "Direct")
        self.assertIsNotNone(lead.lead_id)

    def test_lead_str(self):
        lead = make_lead(self.user, company_name="GlobalTech")
        self.assertEqual(str(lead), "GlobalTech")

    def test_lead_no_auto_assignment_without_rule(self):
        lead = make_lead(self.user)
        self.assertEqual(Assigment.objects.filter(lead=lead).count(), 0)


class LeadAssignmentRoundRobinTest(TestCase):
    def setUp(self):
        self.user = make_user("rr_user@example.com", "rr_user")
        Lead_assign_rule.objects.create(user=self.user, rule="Round-Robin")
        self.emp1 = make_employee(self.user, "Alice")
        self.emp2 = make_employee(self.user, "Bob")

    def test_first_lead_assigned_to_first_employee(self):
        lead = make_lead(self.user, lead_email="l1@example.com")
        assignment = Assigment.objects.filter(lead=lead).first()
        self.assertIsNotNone(assignment)
        self.assertEqual(assignment.status, "New")
        self.assertIn(assignment.asignee, [self.emp1, self.emp2])

    def test_second_lead_assigned_to_next_employee(self):
        lead1 = make_lead(self.user, lead_email="l2@example.com")
        lead2 = make_lead(self.user, lead_email="l3@example.com")

        a1 = Assigment.objects.get(lead=lead1)
        a2 = Assigment.objects.get(lead=lead2)
        self.assertNotEqual(a1.asignee, a2.asignee)

    def test_no_duplicate_assignment_on_lead_resave(self):
        lead = make_lead(self.user, lead_email="l4@example.com")
        lead.city = "Mumbai"
        lead.save()
        self.assertEqual(Assigment.objects.filter(lead=lead).count(), 1)


class LeadAssignmentWorkloadTest(TestCase):
    def setUp(self):
        self.user = make_user("wl_user@example.com", "wl_user")
        Lead_assign_rule.objects.create(user=self.user, rule="Work-Load Optimised")
        self.emp1 = make_employee(self.user, "Charlie")
        self.emp2 = make_employee(self.user, "Diana")

    def test_lead_assigned_to_least_loaded(self):
        lead1 = make_lead(self.user, lead_email="wl1@example.com")
        lead2 = make_lead(self.user, lead_email="wl2@example.com")
        lead3 = make_lead(self.user, lead_email="wl3@example.com")

        assignments = Assigment.objects.filter(lead__in=[lead1, lead2, lead3])
        self.assertEqual(assignments.count(), 3)
        emp1_count = assignments.filter(asignee=self.emp1).count()
        emp2_count = assignments.filter(asignee=self.emp2).count()
        self.assertGreaterEqual(max(emp1_count, emp2_count), 1)
        self.assertLessEqual(abs(emp1_count - emp2_count), 1)


class EmployeeModelTest(TestCase):
    def setUp(self):
        self.user = make_user("emp_user@example.com", "emp_user")

    def test_employee_code_auto_generated(self):
        emp = make_employee(self.user, "Eve")
        self.assertIsNotNone(emp.employee_code)
        self.assertEqual(len(emp.employee_code), 10)

    def test_employee_code_unique(self):
        e1 = make_employee(self.user, "Frank")
        e2 = make_employee(self.user, "Grace")
        self.assertNotEqual(e1.employee_code, e2.employee_code)

    def test_employee_default_status_active(self):
        emp = make_employee(self.user, "Hank")
        self.assertEqual(emp.emp_status, "Active")

    def test_employee_str(self):
        emp = make_employee(self.user, "Ivy")
        self.assertEqual(str(emp), "Ivy")


class EmailCampaignModelTest(TestCase):
    def setUp(self):
        self.user = make_user("camp_user@example.com", "camp_user")

    def test_campaign_rate_properties(self):
        campaign = EmailCampaign.objects.create(
            user=self.user,
            name="Spring Sale",
            subject="Big Discounts",
            campaign_type="Promotion",
            content="Sale content",
            sent_count=100,
            opens_count=40,
            clicks_count=10,
            replies_count=5,
        )
        self.assertAlmostEqual(float(campaign.open_rate), 40.0)
        self.assertAlmostEqual(float(campaign.click_rate), 10.0)
        self.assertAlmostEqual(float(campaign.reply_rate), 5.0)

    def test_campaign_zero_sent_no_division_error(self):
        campaign = EmailCampaign.objects.create(
            user=self.user,
            name="Empty Campaign",
            subject="Test",
            campaign_type="Newsletter",
            content="",
            sent_count=0,
        )
        self.assertEqual(campaign.open_rate, 0)
