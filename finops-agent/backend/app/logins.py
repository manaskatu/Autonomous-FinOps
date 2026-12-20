"""Cognito triggers: write every sign-in and every confirmed sign-up to the login-history table."""
from . import common as c


def handler(event, context):
    try:
        trig = event.get("triggerSource", "")
        attrs = event.get("request", {}).get("userAttributes", {})
        if trig.startswith("PostAuthentication"):
            kind = "SIGN_IN"
        elif trig == "PostConfirmation_ConfirmSignUp":
            kind = "SIGN_UP_CONFIRMED"
        elif trig == "PostConfirmation_ConfirmForgotPassword":
            kind = "PASSWORD_RESET"
        else:
            kind = trig
        c.record_login(attrs.get("sub"), attrs.get("email") or event.get("userName"), kind, "cognito-trigger",
                       detail=f"client {event.get('callerContext', {}).get('clientId', '')}")
    except Exception as e:
        print("trigger failed", repr(e))
    return event  # Cognito requires the event to be returned unchanged
