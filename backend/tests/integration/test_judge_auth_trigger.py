from __future__ import annotations

import unittest

from fixtures.aws_fakes import FakeCognitoIdpClient, FakeLambdaContext
from railfrost.auth.cognito_triggers import judge_post_confirmation_handler


class JudgePostConfirmationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cognito = FakeCognitoIdpClient()

    def test_assigns_only_verified_judge_group(self) -> None:
        event = {
            "triggerSource": "PostConfirmation_ConfirmSignUp",
            "userPoolId": "ap-south-1_JudgePool99",
            "userName": "judge-user-sub",
            "request": {"userAttributes": {"email_verified": "true"}},
        }

        returned = judge_post_confirmation_handler(
            event, FakeLambdaContext(), cognito_client=self.cognito
        )

        self.assertIs(returned, event)
        self.assertEqual(
            self.cognito.group_assignments,
            [
                {
                    "UserPoolId": "ap-south-1_JudgePool99",
                    "Username": "judge-user-sub",
                    "GroupName": "judge",
                }
            ],
        )

    def test_rejects_unverified_email_without_assigning_group(self) -> None:
        event = {
            "triggerSource": "PostConfirmation_ConfirmSignUp",
            "userPoolId": "ap-south-1_JudgePool99",
            "userName": "judge-user-sub",
            "request": {"userAttributes": {"email_verified": "false"}},
        }

        with self.assertRaises(ValueError):
            judge_post_confirmation_handler(
                event, FakeLambdaContext(), cognito_client=self.cognito
            )

        self.assertEqual(self.cognito.group_assignments, [])
