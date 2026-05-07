"""
Stage Scheduler - Creates Planning_WF stages with sequential timing
File: Spout/stage_scheduler.py
"""

from django.utils import timezone
from django.db import transaction
from datetime import datetime, timedelta
from decimal import Decimal
from .models import Production_Plan, Planning_WF, Production_WF, Assign_Resources
import logging

logger = logging.getLogger(__name__)


class SequentialStageScheduler:
    """
    Creates Planning_WF stages with sequential timing
    - Stage 2 starts AFTER Stage 1 ends
    - TAT converted to actual calendar dates
    - Skips weekends in calculations
    """
    
    def __init__(self, user):
        self.user = user
        self.working_hours_per_day = 9  # Standard working hours
    
    def convert_tat_to_days(self, tat_value, tat_choice):
        """
        Convert TAT (Turn Around Time) to number of days
        
        Args:
            tat_value: Numeric TAT value
            tat_choice: 'Hours', 'Days', 'Weeks', 'Months'
        
        Returns:
            int: Number of days
        """
        try:
            tat_value = float(tat_value) if tat_value else 0
            
            if tat_choice == 'Hours':
                # Round up hours to days (9 hours = 1 day)
                days = max(1, int((tat_value + self.working_hours_per_day - 1) / self.working_hours_per_day))
            elif tat_choice == 'Days':
                days = int(tat_value)
            elif tat_choice == 'Weeks':
                days = int(tat_value * 7)
            elif tat_choice == 'Months':
                days = int(tat_value * 30)
            else:
                days = 1  # Default fallback
            
            logger.debug(f"TAT Conversion: {tat_value} {tat_choice} → {days} days")
            return max(1, days)  # Minimum 1 day
        
        except Exception as e:
            logger.error(f"Error converting TAT: {str(e)}")
            return 1
    
    def add_business_days(self, start_date, days_to_add):
        """
        Add business days to a date, skipping weekends
        
        Args:
            start_date: Starting date (date object)
            days_to_add: Number of business days to add
        
        Returns:
            date: End date
        """
        try:
            current_date = start_date
            days_added = 0
            
            while days_added < days_to_add:
                current_date += timedelta(days=1)
                
                # Skip Saturday (5) and Sunday (6)
                if current_date.weekday() < 5:
                    days_added += 1
            
            return current_date
        
        except Exception as e:
            logger.error(f"Error adding business days: {str(e)}")
            return start_date + timedelta(days=days_to_add)
    
    def create_sequential_planning_stages(self, production_plan, production_start_date):
        """
        Create Planning_WF stages with SEQUENTIAL timing
        Each stage waits for the previous stage to complete
        
        Args:
            production_plan: Production_Plan object
            production_start_date: Date when production should start (date object)
        
        Returns:
            dict with creation result
        """
        try:
            # Get master workflow stages (ordered by step number)
            item_ref = production_plan.inv_item or production_plan.prod_master
            item_filter = {'inv_item': production_plan.inv_item} if production_plan.inv_item else {'prod_master': production_plan.prod_master}
            master_stages = Production_WF.objects.filter(
                user=self.user,
                **item_filter
            ).order_by('pwf_step_number')

            if not master_stages.exists():
                item_name = item_ref.item_name if hasattr(item_ref, 'item_name') else getattr(item_ref, 'prod_master_name', 'N/A')
                logger.warning(f"No master workflow stages defined for {item_name}")
                return {
                    'success': False,
                    'error': 'No master workflow stages defined',
                    'stages_created': 0
                }
            
            num_stages = master_stages.count()
            logger.info(f"📅 Creating {num_stages} sequential stages starting {production_start_date}")
            
            created_stages = []
            current_start_date = production_start_date
            
            with transaction.atomic():
                for master_stage in master_stages:
                    # Convert TAT to days
                    tat_days = self.convert_tat_to_days(
                        master_stage.tat,
                        master_stage.tat_choice
                    )
                    
                    logger.info(f"TAT Conversion: {master_stage.tat} {master_stage.tat_choice} → {tat_days} days")
                    
                    # Calculate end date (skip weekends)
                    current_end_date = self.add_business_days(current_start_date, tat_days)
                    
                    # Convert dates to timezone-aware datetimes
                    start_datetime = timezone.make_aware(
                        datetime.combine(current_start_date, datetime.min.time())
                    )
                    end_datetime = timezone.make_aware(
                        datetime.combine(current_end_date, datetime.min.time())
                    )
                    
                    # Create Planning_WF stage with safe field access
                    planning_data = {
                        'user': self.user,
                        'prod_plan': production_plan,
                        'prod_master': production_plan.prod_master,
                        'pwf_step': master_stage.pwf_step,  # CharField - stage name
                        'pwf_step_number': master_stage.pwf_step_number,  # BigIntegerField - stage number
                        'tat': master_stage.tat,  # BigIntegerField - turnaround time
                        'tat_choice': master_stage.tat_choice,  # CharField with choices
                        'start_time': start_datetime,  # DateTimeField
                        'end_time': end_datetime,  # DateTimeField
                        'production_actions': 'Pending',  # CharField with choices (not 'stage_status')
                    }

                    if hasattr(master_stage, 'quality_metric') and master_stage.quality_metric:
                        planning_data['quality_metric'] = master_stage.quality_metric
                    
                    try:
                        planning_stage = Planning_WF.objects.create(**planning_data)
                        created_stages.append(planning_stage)
                        
                        logger.info(
                            f"  ✅ Stage {master_stage.pwf_step_number}: {master_stage.pwf_step} | "
                            f"Start: {current_start_date} → End: {current_end_date} ({tat_days} days)"
                        )
                        
                    except Exception as create_error:
                        logger.error(
                            f"❌ Failed to create planning stage {master_stage.pwf_step_number}: {str(create_error)}",
                            exc_info=True
                        )
                        raise
                    
                    # Next stage starts 1 day after this stage ends
                    current_start_date = self.add_business_days(current_end_date, 1)
            
            # Final completion date is the last stage's end date
            final_completion_date = created_stages[-1].end_time.date()
            total_days = (final_completion_date - production_start_date).days
            
            logger.info(
                f"✅ Created {len(created_stages)} sequential stages. "
                f"Final completion: {final_completion_date}"
            )
            
            return {
                'success': True,
                'stages_created': len(created_stages),
                'stages': created_stages,
                'production_completion_date': final_completion_date,
                'total_days': total_days,
                'start_date': production_start_date,
                'end_date': final_completion_date
            }
        
        except Exception as e:
            logger.error(f"Error creating sequential stages: {str(e)}", exc_info=True)
            return {
                'success': False,
                'error': str(e),
                'stages_created': 0
            }
        

        