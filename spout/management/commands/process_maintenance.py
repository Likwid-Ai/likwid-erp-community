"""
Django Management Command: process_maintenance
Run via: python manage.py process_maintenance

This command should be scheduled to run daily via cron:
    0 1 * * * cd /path/to/project && python manage.py process_maintenance >> /var/log/maintenance.log 2>&1

Or via django-crontab (add to settings.py):
    CRONJOBS = [
        ('0 1 * * *', 'django.core.management.call_command', ['process_maintenance'])
    ]
"""

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from spout.maintenance_service import MaintenanceAutomationService
import logging
import json

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Process maintenance scheduling: update overdue records and generate pending maintenance'
    
    def add_arguments(self, parser):
        parser.add_argument(
            '--user-id',
            type=int,
            help='Process maintenance only for a specific user ID',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Show what would be done without making changes',
        )
        parser.add_argument(
            '--verbose',
            action='store_true',
            help='Show detailed output',
        )
        parser.add_argument(
            '--json',
            action='store_true',
            help='Output results as JSON',
        )
    
    def handle(self, *args, **options):
        start_time = timezone.now()
        self.verbose = options.get('verbose', False)
        self.json_output = options.get('json', False)
        dry_run = options.get('dry_run', False)
        user_id = options.get('user_id')
        
        # Get user if specified
        user = None
        if user_id:
            from django.contrib.auth import get_user_model
            User = get_user_model()
            try:
                user = User.objects.get(id=user_id)
                self.log_info(f"Processing maintenance for user: {user.username} (ID: {user_id})")
            except User.DoesNotExist:
                raise CommandError(f'User with ID {user_id} does not exist')
        
        if dry_run:
            self.log_info("DRY RUN MODE - No changes will be made")
            self._dry_run(user)
            return
        
        # Initialize service and process
        service = MaintenanceAutomationService(user)
        results = service.process_all_maintenance(user)
        
        # Calculate duration
        duration = (timezone.now() - start_time).total_seconds()
        results['duration_seconds'] = round(duration, 2)
        
        # Output results
        if self.json_output:
            self.stdout.write(json.dumps(results, indent=2, default=str))
        else:
            self._print_results(results)
        
        # Set exit code based on success
        if not results.get('success', True):
            raise CommandError(f"Maintenance processing failed: {results.get('error', 'Unknown error')}")
    
    def _dry_run(self, user=None):
        """Show what would be done without making changes"""
        from spout.models import MaintenanceRule, MaintenanceRecord
        from django.utils import timezone
        
        today = timezone.now().date()
        
        # Check for overdue maintenance
        overdue_query = MaintenanceRecord.objects.filter(
            status__in=['Scheduled', 'In Progress'],
            scheduled_date__lt=today
        )
        if user:
            overdue_query = overdue_query.filter(user=user)
        
        overdue_count = overdue_query.count()
        self.log_info(f"\nWould mark {overdue_count} maintenance records as OVERDUE:")
        for record in overdue_query[:10]:
            self.log_info(f"  - {record.title} ({record.machinery.asset_name}) - Due: {record.scheduled_date}")
        if overdue_count > 10:
            self.log_info(f"  ... and {overdue_count - 10} more")
        
        # Check for rules that might generate maintenance
        rules_query = MaintenanceRule.objects.filter(
            is_active=True,
            is_recurring=True
        )
        if user:
            rules_query = rules_query.filter(user=user)
        
        self.log_info(f"\nActive rules that may generate maintenance: {rules_query.count()}")
        for rule in rules_query[:10]:
            self.log_info(f"  - {rule.rule_name} ({rule.machinery.asset_name}) - Every {rule.recurrence_interval} {rule.recurrence_type}")
        
        self.log_info("\n[DRY RUN COMPLETE - No changes made]")
    
    def _print_results(self, results):
        """Print human-readable results"""
        self.log_info("\n" + "="*60)
        self.log_info("MAINTENANCE PROCESSING RESULTS")
        self.log_info("="*60)
        
        # Timestamp
        self.log_info(f"Timestamp: {results.get('timestamp', 'N/A')}")
        self.log_info(f"Duration: {results.get('duration_seconds', 'N/A')} seconds")
        self.log_info(f"Status: {'SUCCESS' if results.get('success', True) else 'FAILED'}")
        
        # Overdue updates
        overdue = results.get('overdue_update', {})
        self.log_info(f"\nOverdue Records Updated: {overdue.get('updated_count', 0)}")
        if self.verbose and overdue.get('records'):
            for record in overdue['records'][:5]:
                self.log_info(f"  - {record.get('title')} ({record.get('machinery__asset_name')})")
        
        # Generation results
        gen = results.get('generation', {})
        self.log_info(f"\nMaintenance Records Generated: {len(gen.get('generated', []))}")
        self.log_info(f"Rules Skipped (not due yet): {len(gen.get('skipped', []))}")
        self.log_info(f"Errors: {len(gen.get('errors', []))}")
        
        if self.verbose and gen.get('details'):
            self.log_info("\nGenerated Maintenance Details:")
            for detail in gen['details'][:10]:
                self.log_info(
                    f"  - {detail.get('rule_name')} ({detail.get('machinery')}) "
                    f"-> Scheduled: {detail.get('scheduled_date')}"
                )
        
        if gen.get('errors'):
            self.log_info("\nErrors encountered:")
            for error in gen['errors']:
                if isinstance(error, dict):
                    self.log_info(f"  - Rule {error.get('rule_id')}: {error.get('error')}")
                else:
                    self.log_info(f"  - {error}")
        
        self.log_info("\n" + "="*60)
    
    def log_info(self, message):
        """Write to stdout with style"""
        if not self.json_output:
            self.stdout.write(message)