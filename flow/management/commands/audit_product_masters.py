from django.core.management.base import BaseCommand
from django.db.models import Q

from flow.models import Inv_Item, Orders, Product_Master


class Command(BaseCommand):
    help = "Read-only audit of Product_Master to Inv_Item linkage."

    def add_arguments(self, parser):
        parser.add_argument("--user-id", type=int, default=None, help="Optional user id filter")

    def handle(self, *args, **options):
        user_id = options.get("user_id")

        masters = Product_Master.objects.all().order_by("id")
        if user_id:
            masters = masters.filter(user_id=user_id)

        if not masters.exists():
            self.stdout.write(self.style.WARNING("No Product_Master records found."))
            return

        self.stdout.write("=== Product_Master -> Inv_Item Audit (READ ONLY) ===")
        self.stdout.write("No data is changed by this command.\n")

        linked_count = 0
        unlinked_count = 0

        for pm in masters:
            linked_items = Inv_Item.objects.filter(
                Q(user=pm.user),
                Q(item_name__iexact=pm.prod_master_name)
                | Q(id__in=Orders.objects.filter(prod_master=pm).values_list("inv_item_id", flat=True)),
            ).distinct()

            if linked_items.exists():
                linked_count += 1
                items_text = ", ".join(
                    f"{it.id}:{it.item_name} [{it.item_type}]" for it in linked_items
                )
                status = "LINKED"
            else:
                unlinked_count += 1
                items_text = "-"
                status = "UNLINKED"

            self.stdout.write(
                f"PM#{pm.id} | user={pm.user_id} | name={pm.prod_master_name} | {status} | inv_items={items_text}"
            )

        self.stdout.write("\n=== Summary ===")
        self.stdout.write(f"Total Product_Master records: {masters.count()}")
        self.stdout.write(f"Linked: {linked_count}")
        self.stdout.write(f"Unlinked: {unlinked_count}")
