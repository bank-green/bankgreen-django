import json
import logging
import re

from django.db.models import Case, Count, Q, When

import graphene
from django_countries import countries
from django_countries.graphql.types import Country
from django_filters import BooleanFilter, CharFilter, ChoiceFilter, FilterSet, MultipleChoiceFilter
from graphene import Scalar, relay
from graphene_django import DjangoListField, DjangoObjectType
from graphene_django.filter import DjangoFilterConnectionField, TypedFilter
from graphql import FieldNode, FragmentSpreadNode, GraphQLError, StringValueNode
from markdown import markdown
from markdown.extensions.footnotes import FootnoteExtension

from brand.models.commentary import RatingChoice
from utils.brand_utils import filter_json_field

from .models import Brand as BrandModel
from .models import BrandFeature as BrandFeatureModel
from .models import Commentary as CommentaryModel
from .models import EmbraceCampaign as EmbraceCampaignModel
from .models import FeatureType as FeatureModel
from .models.commentary import InstitutionCredential as InstitutionCredentialModel
from .models.commentary import InstitutionType as InstitutionTypeModel
from .models.state import State as StateModel

logger = logging.getLogger(__name__)


class BrandFilter(FilterSet):
    choices = tuple(countries)

    country = ChoiceFilter(choices=choices, method="filter_countries")

    def filter_countries(self, queryset, name, value):
        return queryset.filter(countries__contains=value).order_by("name")

    rating = MultipleChoiceFilter(
        method="filter_rating", field_name="commentary__rating", choices=RatingChoice.choices
    )

    # rating_inherited = MultipleChoiceFilter(field_name="commentary__rating_inherited", choices=RatingChoice.choices)

    recommended_only = BooleanFilter(
        field_name="commentary__show_on_sustainable_banks_page", method="filter_recommended"
    )

    def filter_recommended(self, queryset, name, value):
        # Return banks with 'show_on_sustainable_banks_page' and order results
        # by those with top_pick first, then fossil_free_alliance, then
        # sort on direct ratings, and finally list those with inherited
        # ratings if any. Since inherited ratings can't be accessed in db query,
        # ordering that includes inherited rating would be better done on the
        # client side. This provides a decent default though.

        # Treat 'recommendedOnly: false' as if filter wasn't included
        if value is False:
            return queryset

        recommended_qs = queryset.filter(commentary__show_on_sustainable_banks_page=True)

        # Add a numerical rank for direct ratings so we can then use it to sort
        # appropriately.
        recommended_qs = recommended_qs.annotate(
            rating_num=Case(
                When(commentary__rating=RatingChoice.GREAT, then=1),
                When(commentary__rating=RatingChoice.GOOD, then=10),
                When(commentary__rating=RatingChoice.OK, then=100),
                default=100000,
            )
        ).order_by("-commentary__top_pick", "-commentary__fossil_free_alliance", "rating_num")

        return recommended_qs

    display_on_website = BooleanFilter(field_name="commentary__display_on_website")

    features = TypedFilter(
        method="filter_features", lookup_expr="in", input_type=graphene.List(graphene.String)
    )

    top_pick = BooleanFilter(field_name="commentary__top_pick")

    fossil_free_alliance = BooleanFilter(field_name="commentary__fossil_free_alliance")

    def filter_features(self, queryset, name, value):
        # return all brands that have "Yes" or "Maybe" for all given features
        for v in value:
            queryset = queryset.filter(
                bank_features__feature__name=v, bank_features__offered__in=["Yes", "Maybe"]
            )
        return queryset

    def filter_rating(self, queryset, name, value):
        # ratings matching the query exactly
        direct_matches_qs = queryset.filter(commentary__rating__in=value)

        # some brands have inherited ratings defined as a property
        inherited_matches_pks = [
            x.pk
            for x in queryset.filter(commentary__rating=RatingChoice.INHERIT)
            if x.commentary.rating_inherited in value
        ]

        inheritors_qs = queryset.filter(Q(pk__in=inherited_matches_pks))

        return direct_matches_qs | inheritors_qs

    state_physical_branch = CharFilter(field_name="state_physical_branch__tag", lookup_expr="exact")
    state_licensed = CharFilter(field_name="state_licensed__tag", lookup_expr="exact")

    class Meta:
        model = BrandModel
        fields = []


class State(DjangoObjectType):
    class Meta:
        model = StateModel


class HtmlFromMarkdown(Scalar):
    """Markdown parsed into HTML"""

    @staticmethod
    def serialize(md):
        extensions = ["markdown_link_attr_modifier", FootnoteExtension()]
        extension_configs = {"markdown_link_attr_modifier": {"new_tab": "external_only"}}
        return markdown(md, extensions=extensions, extension_configs=extension_configs)


class InstitutionTypeType(DjangoObjectType):
    class Meta:
        model = InstitutionTypeModel


class InstitutionCredentialType(DjangoObjectType):
    class Meta:
        model = InstitutionCredentialModel


class JSONScalar(Scalar):
    @staticmethod
    def serialize(value):
        return value

    @staticmethod
    def parse_literal(node):
        if isinstance(node, StringValueNode):
            try:
                return json.loads(node.value)
            except (ValueError, TypeError) as e:
                raise GraphQLError(f"Invalid JSON input: {e}")

    @staticmethod
    def parse_value(value):
        try:
            return json.loads(value)
        except (ValueError, TypeError) as e:
            raise GraphQLError(f"Invalid JSON input: {e}")


class HarvestData(graphene.ObjectType):
    customers_served = JSONScalar()
    deposit_products = JSONScalar()
    financial_features = JSONScalar()
    services = JSONScalar()
    institutional_information = JSONScalar()
    policies = JSONScalar()
    loan_products = JSONScalar()
    interest_rates = JSONScalar()


class HarvestDataDictionary(graphene.ObjectType):
    features = graphene.Field(HarvestData)
    tag = graphene.String()


class Brand(DjangoObjectType):
    """ """

    countries = graphene.List(Country)
    harvest_data = graphene.Field(HarvestData)

    class Meta:
        model = BrandModel
        fields = [
            "tag",
            "name",
            "website",
            "countries",
            "commentary",
            "bank_features",
            "aliases",
            "state_licensed",
            "state_physical_branch",
        ]
        interfaces = (relay.Node,)
        filterset_class = BrandFilter

    def resolve_harvest_data(self, info, **kwargs):
        try:
            if not self.commentary.feature_json:
                return None

            requested_fields = [
                field.name.value for field in info.field_nodes[0].selection_set.selections
            ]

            filtered_data = filter_harvest_data(
                self.commentary.feature_json, requested_fields, **kwargs
            )
            return HarvestData(**filtered_data)
        except:
            return None


class Commentary(DjangoObjectType):
    last_reviewed = graphene.DateTime()
    description1 = HtmlFromMarkdown()
    description2 = HtmlFromMarkdown()
    description3 = HtmlFromMarkdown()
    from_the_website = HtmlFromMarkdown()
    headline = HtmlFromMarkdown()
    subtitle = HtmlFromMarkdown()
    rating_inherited = graphene.Field(
        graphene.String, resolver=lambda obj, info: obj.rating_inherited
    )
    top_pick = graphene.Boolean()
    harvest_data = graphene.Field(
        HarvestData,
        customers_served=graphene.String(),
        deposit_products=graphene.String(),
        financial_features=graphene.String(),
        services=graphene.String(),
        institutional_information=graphene.String(),
        policies=graphene.String(),
        loan_products=graphene.String(),
        interest_rates=graphene.String(),
    )

    def resolve_top_pick(obj, info):
        return obj.top_pick

    def resolve_harvest_data(self, info, **kwargs):
        """returns filtered feature yaml"""
        try:
            if not self.feature_json:
                raise GraphQLError(f"No harvest data found for brand tag: {self.brand.tag}")
            requested_fields = [
                field.name.value for field in info.field_nodes[0].selection_set.selections
            ]

            filtered_data = filter_harvest_data(self.feature_json, requested_fields, **kwargs)
            return HarvestData(**filtered_data)
        except Exception as e:
            logging.error(f"Error fetching harvest data for {self.brand.tag}: {str(e)}")
            return None

    class Meta:
        model = CommentaryModel
        filter_fields = [
            "rating",
            "display_on_website",
            "show_on_sustainable_banks_page",
            "embrace_campaign",
        ]
        interfaces = (relay.Node,)
        convert_choices_to_enum = False


class Feature(DjangoObjectType):
    class Meta:
        model = FeatureModel
        fields = "__all__"


class BrandFeature(DjangoObjectType):
    name = graphene.String()
    description = graphene.String()

    def resolve_name(obj, info):
        return obj.feature.name

    def resolve_description(obj, info):
        return obj.feature.description

    class Meta:
        model = BrandFeatureModel
        fields = "__all__"
        convert_choices_to_enum = False


class EmbraceCampaignType(DjangoObjectType):
    class Meta:
        model = EmbraceCampaignModel
        fields = ("id", "name", "description", "configuration")


def filter_harvest_data(cached_harvest_data, requested_fields, **kwargs):
    # Apply filters
    filtered_data = {}
    try:
        requested_fields = [
            re.sub("([a-z])([A-Z])", r"\1_\2", field).lower() for field in requested_fields
        ]

        # iterate over query params
        for field, value in kwargs.items():
            filtered_data[field] = filter_json_field(cached_harvest_data[field], value)

        # iterate over query requested fields
        for field in set(requested_fields) - (set(kwargs.keys())):
            field = re.sub("([a-z])([A-Z])", r"\1_\2", field).lower()
            try:
                filtered_data[field] = cached_harvest_data[field]
            except KeyError:
                continue

        return filtered_data
    except Exception as error:
        logger.error(f"Error filtering harvest data: {str(error)}")
        raise GraphQLError("Error filtering harvest data.")


class HarvestDataFilterInput(graphene.InputObjectType):
    customers_served = graphene.List(graphene.String)
    deposit_products = graphene.List(graphene.String)
    loan_products = graphene.List(graphene.String)
    services = graphene.List(graphene.String)


class Query(graphene.ObjectType):
    node = relay.Node.Field()
    commentary = relay.Node.Field(Commentary)
    commentaries = DjangoFilterConnectionField(Commentary)
    brand = graphene.Field(Brand, tag=graphene.Argument(graphene.String, required=True))

    brand_by_name = graphene.Field(Brand, name=graphene.Argument(graphene.String, required=True))

    embrace_campaigns = graphene.List(EmbraceCampaignType)

    brands_filtered_by_embrace_campaign = graphene.List(
        Brand, id=graphene.Argument(graphene.Int, required=True)
    )

    harvest_data = graphene.Field(
        HarvestData,
        tag=graphene.String(required=True),
        customers_served=graphene.String(),
        deposit_products=graphene.String(),
        financial_features=graphene.String(),
        services=graphene.String(),
        institutional_information=graphene.String(),
        policies=graphene.String(),
        loan_products=graphene.String(),
        interest_rates=graphene.String(),
    )

    all_harvest_data = graphene.List(
        HarvestDataDictionary,
        customers_served=graphene.String(),
        deposit_products=graphene.String(),
        financial_features=graphene.String(),
        services=graphene.String(),
        institutional_information=graphene.String(),
        policies=graphene.String(),
        loan_products=graphene.String(),
        interest_rates=graphene.String(),
    )

    def resolve_brand(root, info, tag):
        return BrandModel.objects.get(tag=tag)

    def resolve_brand_by_name(root, info, name):
        return BrandModel.objects.get(name=name)

    def resolve_embrace_campaigns(root, info):
        return EmbraceCampaignModel.objects.all()

    def resolve_brands_filtered_by_embrace_campaign(root, info, id):
        embrace_campaign_obj = EmbraceCampaignModel.objects.get(id=id)
        brand_countries = []
        for commentary_obj in embrace_campaign_obj.commentary_set.all():
            brand_countries.append(
                {
                    "name": commentary_obj.brand.name,
                    "website": commentary_obj.brand.website,
                    "tag": commentary_obj.brand.tag,
                    "aliases": commentary_obj.brand.aliases,
                    "countries": commentary_obj.brand.countries,
                }
            )
        return [Brand(**brand_data) for brand_data in brand_countries]

    def resolve_harvest_data(self, info, tag, **kwargs):
        try:
            # fetch feature yaml data from commentary model filtered by tag
            brand_qs = BrandModel.objects.get(tag=tag)
            cached_data = brand_qs.commentary.feature_json
            requested_fields = [
                field.name.value for field in info.field_nodes[0].selection_set.selections
            ]

            # if feature yaml is null, raise graphql error for not found
            if not cached_data:
                raise GraphQLError(f"No harvest data found for brand tag: {tag}")

            filtered_data = filter_harvest_data(cached_data, requested_fields, **kwargs)
            if not filtered_data:
                raise GraphQLError(f"No matching data found for brand tag: {tag}")

            return HarvestData(**filtered_data)
        except json.JSONDecodeError as e:
            logger.error(f"Error decoding harvest data for {tag}: {str(e)}")
            raise GraphQLError("Invalid harvest data format.")
        except Exception as e:
            logger.error(f"Unexpected error resolving harvest data for {tag}: {str(e)}")
            return

    def resolve_all_harvest_data(self, info, **kwargs):
        commentary_queries = CommentaryModel.objects.all()
        tag_feature_json_dict = {
            query.brand.tag: query.feature_json for query in commentary_queries
        }

        filtered_data = []

        try:
            requested_fields = []
            features_field = next(
                (
                    field
                    for field in info.field_nodes[0].selection_set.selections
                    if field.name.value == "features"
                ),
                None,
            )
            if features_field and features_field.selection_set:
                requested_fields = features_field.selection_set.selections
                requested_fields = [field.name.value for field in requested_fields]

            for tag, feature_json in tag_feature_json_dict.items():
                filtered_data.append(
                    {
                        "tag": tag,
                        "features": (
                            filter_harvest_data(feature_json, requested_fields, **kwargs)
                            if feature_json
                            else {}
                        ),
                    }
                )

            return [HarvestDataDictionary(**data) for data in filtered_data]
        except Exception as e:
            logger.error(f"Unexpected error resolving all harvest data: {str(e)}")
            raise GraphQLError("Unexpected error resolving harvest data.")

    brands = DjangoFilterConnectionField(Brand, harvest_data=HarvestDataFilterInput())

    def resolve_brands(self, info, harvest_data=None, **kwargs):
        fields = requested_field_names(info)
        queryset = BrandModel.objects.all()
        if fields & {"commentary", "harvestData"}:
            queryset = queryset.select_related("commentary")
        if "institutionType" in fields:
            queryset = queryset.prefetch_related("commentary__institution_type")
        if "stateLicensed" in fields:
            queryset = queryset.prefetch_related("state_licensed")
        filterset = BrandFilter(data=kwargs, queryset=queryset)

        if filterset.is_valid():
            result = filterset.qs
            if harvest_data:
                result = result.filter(harvest_data_filter_q(harvest_data))
        else:
            result = queryset

        return result

    features = DjangoListField(Feature)


def requested_field_names(info):
    names = set()

    def walk(selection_set):
        for selection in selection_set.selections if selection_set else []:
            if isinstance(selection, FragmentSpreadNode):
                walk(info.fragments[selection.name.value].selection_set)
                continue
            if isinstance(selection, FieldNode):
                names.add(selection.name.value)
            walk(selection.selection_set)

    for node in info.field_nodes:
        walk(node.selection_set)
    return names


def harvest_data_filter_q(requested_fields):
    base_path = "commentary__feature_json__"

    query = Q()
    if not requested_fields:
        return query
    for key in requested_fields:
        path = base_path + key
        for feature in requested_fields[key]:
            is_feature_offered = {f"{path}__{feature.strip()}__offered": True}
            query &= Q(**is_feature_offered)
    return query


# potentially dead: nothing appears to import this directly anymore, see root schema.py instead
schema = graphene.Schema(query=Query)
