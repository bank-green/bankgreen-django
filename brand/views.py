import csv
import json
from datetime import datetime

from django.conf import settings
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.views import PasswordResetView
from django.core import serializers
from django.core.cache import cache
from django.core.exceptions import ObjectDoesNotExist
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse

from scripts.check_duplicates import return_all_duplicates
from scripts.find_missing_brands_vs_pages import (
    get_missing_brand_and_bankpages,
    get_missing_sfi_brands_and_pages,
    get_ref_id,
)
from utils.brand_utils import concat_brand_feature_data, get_institution_data

from .models import Brand


def update_success(request):
    template_name = "update_success.html"

    return render(request, template_name)


def brand_redirect(request, tag):
    try:
        brand_id = Brand.objects.get(tag=tag).pk
        admin_record_url = reverse("admin:brand_brand_change", args=[brand_id])
        return redirect(admin_record_url)
    except Brand.DoesNotExist:
        raise Http404(f"A brand with the tag {tag} was not found")


def calendar_redirect(request):
    return redirect(settings.SEMI_PUBLIC_CALENDAR_URL)


def serialize_brand_model_to_json():
    """
    serialize brand, commentary, brandfeature models
    return serialized records in memory
    """

    results = []
    institute_dict = {}

    brand_instances = Brand.objects.select_related("commentary").all()
    instutute_type_data, instutute_credential_data = get_institution_data()

    for brand_instance in brand_instances:
        brand_serialized_data = serializers.serialize(
            "json", [brand_instance], use_natural_primary_keys=True, use_natural_foreign_keys=True
        )
        commentary_data = []
        try:
            commentary_serialized_data = serializers.serialize(
                "json",
                [brand_instance.commentary],
                use_natural_primary_keys=True,
                use_natural_foreign_keys=True,
            )
            commentary_data = json.loads(commentary_serialized_data)
        except ObjectDoesNotExist:
            pass

        brand_data = json.loads(brand_serialized_data)

        feature_data = concat_brand_feature_data(brand_id=brand_data[0]["pk"])

        institute_dict["institution_type"] = ",".join([data.name for data in instutute_type_data])
        institute_dict["institution_credentials"] = ",".join(
            [data.name for data in instutute_credential_data]
        )

        brand_data[0]["fields"]["brand_id"] = brand_data[0]["pk"]
        brand_data[0]["fields"]["countries"] = ",".join(
            [country.name for country in brand_instance.countries]
        )
        if commentary_data:
            brand_data[0]["fields"].update(commentary_data[0]["fields"])
        brand_data[0]["fields"].update(feature_data)
        brand_data[0]["fields"].update(institute_dict)
        results.append(brand_data[0])

    return results


@staff_member_required
def export_csv(request):
    """
    This function is used to export Brand related data into the csv file.
    """

    csv_file_name = f"data_{datetime.now().strftime('%Y_%m_%d-%I_%M_%S_%p')}.csv"

    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f"attachment;filename={csv_file_name}"

    data = serialize_brand_model_to_json()

    # Create a CSV writer object
    csv_writer = csv.writer(response)

    if data:
        # Write the header (column names)
        header = sorted(data[0]["fields"].keys())
        csv_writer.writerow(header)

        # Write the data rows
        for item in data:
            csv_writer.writerow([item["fields"].get(col, "") for col in header])

    return response


@staff_member_required
def check_duplicates(request):
    suggested_duplicates = return_all_duplicates()
    return render(request, "button.html", context={"suggested_duplicates": suggested_duplicates})


@staff_member_required
def check_prismic_mismatches(request):
    """
    Return dict of mismatched brands, sfi brands, bankpages and sfipages
    """
    missing_brands_pages = {}
    ref = get_ref_id()

    missing_brands_pages.update(get_missing_brand_and_bankpages(ref))
    missing_brands_pages.update(get_missing_sfi_brands_and_pages(ref))

    return render(
        request,
        "missing_brand_vs_prismic_pages.html",
        context={"missing_brands_pages": missing_brands_pages},
    )


@staff_member_required
def clear_cache(request):
    """
    Clears django.core.cache, as used by the graphql brand queries
    at bankgreen-django/brand/schema.py > resolve_brands
    """
    cache.clear()
    return HttpResponse(status=204)


class CustomPasswordResetView(PasswordResetView):
    pass
