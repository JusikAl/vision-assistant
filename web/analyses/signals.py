from functools import partial
from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver
from .models import UploadedImage


@receiver(post_delete, sender=UploadedImage)
def delete_private_file(sender, instance, **kwargs):
    # Only remove the file after the database transaction actually commits.
    transaction.on_commit(partial(instance.image.storage.delete, instance.image.name))
