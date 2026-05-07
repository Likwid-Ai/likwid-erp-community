from celery import shared_task
import requests
import datetime
from django.contrib.auth import get_user_model
from .models import IndiaMartWebhook, Leads

@shared_task
def fetch_indiamart_leads_task(user_id):
    """Celery Task to Fetch Buy Leads from IndiaMART."""
    User = get_user_model()
    try:
        user = User.objects.get(id=user_id)
        webhook = IndiaMartWebhook.objects.get(user=user)
        api_key = webhook.api_key
    except (User.DoesNotExist, IndiaMartWebhook.DoesNotExist):
        return "User or API Key Not Found"

    start_date = (datetime.datetime.now() - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    end_date = datetime.datetime.now().strftime("%Y-%m-%d")

    url = f"https://mapi.indiamart.com/wservce/enquiry/listing/?glusr_crm_key={api_key}&start_time={start_date}&end_time={end_date}&flag=all&count=50"

    response = requests.get(url)
    
    if response.status_code != 200:
        return "Error Fetching Leads"

    data = response.json()

    if "RESPONSE" not in data:
        return "Invalid API Response"

    for lead in data.get("RESPONSE", []):
        Leads.objects.create(
            user=user,
            first_name=lead.get("SENDERNAME", "Unknown").split(" ")[0],
            last_name=" ".join(lead.get("SENDERNAME", "Unknown").split(" ")[1:]) or "N/A",
            company_name=lead.get("COMPANYNAME", "Unknown"),
            phn_num=lead.get("MOB", "Not provided"),
            lead_email=lead.get("EMAIL", "Not provided"),
            requirement=lead.get("SUBJECT", "No details provided"),
            city=lead.get("CITY", ""),
            state=lead.get("STATE", ""),
            country=lead.get("COUNTRY_ISO", ""),
            source="IndiaMART-BuyLead"
        )

    return "IndiaMART Buy Leads Fetched Successfully!"
