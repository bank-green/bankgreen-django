import secrets

from django.conf import settings

from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import AuthenticationFailed


class SingleTokenAuthentication(TokenAuthentication):
    def authenticate(self, request) -> None:
        auth_header = request.headers.get("Authorization")
        if not auth_header:
            raise AuthenticationFailed("Authentication credentials were not provided.")

        expected_token = getattr(settings, "REST_API_CONTACT_SINGLE_TOKEN", None)
        if not expected_token:
            raise AuthenticationFailed("Invalid token")

        request_token = auth_header.split(" ")[-1]
        if secrets.compare_digest(str(request_token), str(expected_token)):
            return None
        raise AuthenticationFailed("Invalid token")
