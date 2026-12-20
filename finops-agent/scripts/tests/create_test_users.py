"""Creates a throwaway viewer and a throwaway admin in the deployed user pool, signs them in and saves their tokens.

Uses the real sign-up call, then confirms the users the way an administrator would (instead of typing the emailed code).
Settings come from build/outputs.json (written by scripts/deploy.py). Delete the users afterwards:
    python scripts/tests/create_test_users.py --delete
"""
import json
import os
import sys

import boto3

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT = json.load(open(os.path.join(ROOT, "build", "outputs.json")))
TOKENS = os.path.join(ROOT, "build", "tokens.json")
USERS = (("finops.testuser@example.com", False), ("finops.testadmin@example.com", True))
PASSWORD = os.environ.get("TEST_PASSWORD", "TestPassw0rd!2026")
cg = boto3.client("cognito-idp", region_name=OUT["Region"])
pool, client = OUT["UserPoolId"], OUT["UserPoolClientId"]

if "--delete" in sys.argv:
    for name, _ in USERS:
        try:
            cg.admin_delete_user(UserPoolId=pool, Username=name)
            print("deleted", name)
        except cg.exceptions.UserNotFoundException:
            pass
    if os.path.exists(TOKENS):
        os.remove(TOKENS)
    sys.exit(0)

tokens = {}
for name, is_admin in USERS:
    try:
        cg.sign_up(ClientId=client, Username=name, Password=PASSWORD, UserAttributes=[{"Name": "email", "Value": name}])
        cg.admin_confirm_sign_up(UserPoolId=pool, Username=name)
    except cg.exceptions.UsernameExistsException:
        pass
    if is_admin:
        cg.admin_add_user_to_group(UserPoolId=pool, Username=name, GroupName=OUT.get("AdminGroup", "admins"))
    r = cg.admin_initiate_auth(UserPoolId=pool, ClientId=client, AuthFlow="ADMIN_USER_PASSWORD_AUTH",
                               AuthParameters={"USERNAME": name, "PASSWORD": PASSWORD})["AuthenticationResult"]
    tokens[name] = {"access": r["AccessToken"], "id": r["IdToken"]}
json.dump(tokens, open(TOKENS, "w"))
print("signed in", list(tokens))