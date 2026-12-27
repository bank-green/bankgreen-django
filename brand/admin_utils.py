from django.contrib import admin
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.html import escape, format_html


def link_contacts(contacts=None):
    links = []
    if contacts:
        for contact in contacts:
            url = reverse("admin:%s_%s_change" % ("brand", "contact"), args=(contact.id,))
            link = format_html('<a href="{}" style="font-Size: 14px">{}</a>', url, contact.email)
            links.append(link)
    else:
        url = reverse("admin:%s_%s_changelist" % ("brand", "contact"))
        link = format_html(
            '<br></br><a href="{}" style="font-Size: 14px">Add contact emails</a>', url
        )
        links.append(link)
    return links
