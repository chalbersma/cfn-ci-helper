#!/usr/bin/env python3

"""
Stack selection, command line overrides and failure reporting
"""

import unittest
import unittest.mock
import logging

import moto

import cfnStack
import deploy_cf


def parser_args(**overrides):
    """
    ActionParser arguments for the two stack test category, with overrides
    """

    args = dict(only_profiles=[], stackname=[], category="utest/utest_multi", config=None, stack=None,
                regions=[], capabilities=[], dynamic_tags=[], parameters=[], profiles=[], delete=False)
    args.update(overrides)
    return args


def fake_session(describe_change_set, stack_exists=False):
    """
    A boto3 Session class whose clients are mocks; describe_change_set is what the change set reports
    """

    client = unittest.mock.MagicMock()
    client.list_change_sets.return_value = {"Summaries": []}
    client.create_change_set.return_value = {"Id": "cs-id"}
    client.describe_change_set.return_value = describe_change_set
    if stack_exists:
        client.describe_stacks.return_value = {"Stacks": [{"StackStatus": "UPDATE_COMPLETE"}]}
    else:
        client.describe_stacks.side_effect = Exception("Stack does not exist")

    session = unittest.mock.MagicMock()
    session.return_value.client.return_value = client
    return session


class DeployFixes(unittest.TestCase):

    def setUp(self):
        self.logger = logging.getLogger("DeployFixes")

    def test_stackname_selects_one(self):
        action_obj = cfnStack.ActionParser(**parser_args(stackname=["second"]))

        self.assertEqual(action_obj.errors, {})
        self.assertEqual([x["stack"] for x in action_obj.action_stacks], ["second"])
        self.assertEqual(action_obj.action_stacks[0]["profile"], "default", "No profiles means the default chain")

    def test_stackname_missing_is_an_error(self):
        action_obj = cfnStack.ActionParser(**parser_args(stackname=["first", "third"]))

        self.assertIn("third", action_obj.errors["stacks"])
        self.assertEqual([x["stack"] for x in action_obj.action_stacks], ["first"])

    def test_missing_category_is_an_error(self):
        action_obj = cfnStack.ActionParser(**parser_args(category="utest/no_such_dir"))

        self.assertIn("category", action_obj.errors)
        self.assertEqual(action_obj.action_stacks, [])

    def test_missing_config_is_an_error(self):
        action_obj = cfnStack.ActionParser(**parser_args(category=None, config="utest/no_such.yaml"))

        self.assertIn("config", action_obj.errors)
        self.assertEqual(action_obj.action_stacks, [])

    def test_regions_and_tags_override_the_config(self):
        action_obj = cfnStack.ActionParser(**parser_args(
            stackname=["first"], regions=["eu-west-1", "us-west-2"],
            dynamic_tags=["Team:cli", {"Key": "Url", "Value": "https://example.com:443/x"}]))

        self.assertEqual([x["region"] for x in action_obj.action_stacks], ["eu-west-1", "us-west-2"])
        tags = {x["Key"]: x["Value"] for x in action_obj.action_stacks[0]["stack_cfg"]["tags"]}
        self.assertEqual(tags, {"Team": "cli", "Keep": "yes", "Url": "https://example.com:443/x"})

        untouched = cfnStack.ActionParser(**parser_args(stackname=["first"]))
        self.assertEqual(len(untouched.action_stacks[0]["stack_cfg"]["tags"]), 2, "Config itself is unchanged")

    def test_bad_tag_is_an_error(self):
        action_obj = cfnStack.ActionParser(**parser_args(dynamic_tags=["novalue"]))

        self.assertIn("tags", action_obj.errors)

    def test_single_stack_values_keep_colons(self):
        tricky = "arn:aws:iam::123456789012:role/x # not a comment, {really}"
        action_obj = cfnStack.ActionParser(**parser_args(
            category=None, stack="utest/example_stack_params-moto.json", regions=["us-east-1"],
            parameters=["ThingA:" + tricky, "ThingB:b"], dynamic_tags=["Owner:" + tricky],
            description="Has: a colon"))

        stack_cfg = action_obj.action_stacks[0]["stack_cfg"]
        self.assertEqual({x["ParameterKey"]: x["ParameterValue"] for x in stack_cfg["parameters"]},
                         {"ThingA": tricky, "ThingB": "b"})
        self.assertEqual(stack_cfg["tags"], [{"Key": "Owner", "Value": tricky}])
        self.assertEqual(stack_cfg["description"], "Has: a colon")

    def test_tags_json(self):
        self.assertEqual(deploy_cf.parse_tags_json('{"a": "b:c", "n": 1}'),
                         [{"Key": "a", "Value": "b:c"}, {"Key": "n", "Value": "1"}])
        self.assertEqual(deploy_cf.parse_tags_json('[{"Key": "a", "Value": "b"}]'), [{"Key": "a", "Value": "b"}])
        self.assertEqual(deploy_cf.parse_tags_json(None), [])
        with self.assertRaises(ValueError):
            deploy_cf.parse_tags_json('["a"]')

    @moto.mock_aws
    def test_live_parameter_replaces_configured(self):
        action_obj = cfnStack.ActionParser(**parser_args(stackname=["first"], parameters=["ThingA:live"]))

        this_result = cfnStack.ProcessStack(action_obj.action_stacks[0], confirm=False, live_add=action_obj.live_add)

        self.assertEqual(this_result.stack_cfg["parameters"], [
            {"ParameterKey": "ThingB", "ParameterValue": "b"},
            {"ParameterKey": "ThingA", "ParameterValue": "live"}])
        self.assertIs(this_result.return_status["fail"], False)

    @moto.mock_aws
    def test_invalid_capability_fails(self):
        action_obj = cfnStack.ActionParser(**parser_args(stackname=["first"]))
        action_obj.action_stacks[0]["stack_cfg"]["capabilities"] = ["CAPABILITY_TYPO"]

        this_result = cfnStack.ProcessStack(action_obj.action_stacks[0], confirm=True, live_add=action_obj.live_add)

        self.assertIs(this_result.return_status["fail"], True)
        self.assertEqual(this_result.return_status["stack_valid"], "Invalid (Capabilities)")

    @moto.mock_aws
    def test_execute_timeout_fails(self):
        action_obj = cfnStack.ActionParser(**parser_args(stackname=["first"]))

        this_result = cfnStack.ProcessStack(action_obj.action_stacks[0], confirm=True, execute_timeout=0,
                                            live_add=action_obj.live_add)

        self.assertIs(this_result.return_status["fail"], True)
        self.assertEqual(this_result.return_status["action"], "Timed Out On Update")

    def test_failed_changeset_fails(self):
        action_obj = cfnStack.ActionParser(**parser_args(stackname=["first"]))
        failed = {"Status": "FAILED", "StatusReason": "Parameter ThingA failed to satisfy constraint", "Changes": []}

        with unittest.mock.patch("cfnStack.stack.boto3.session.Session", fake_session(failed)):
            this_result = cfnStack.ProcessStack(action_obj.action_stacks[0], confirm=True, live_add=action_obj.live_add)

        self.assertIs(this_result.return_status["fail"], True)
        self.assertEqual(this_result.return_status["changes"], "ChangeSet Failed")

    def test_empty_changeset_is_not_a_failure(self):
        action_obj = cfnStack.ActionParser(**parser_args(stackname=["first"]))
        empty = {"Status": "FAILED", "Changes": [],
                 "StatusReason": "The submitted information didn't contain changes. Submit different information to create a change set."}

        with unittest.mock.patch("cfnStack.stack.boto3.session.Session", fake_session(empty, stack_exists=True)):
            this_result = cfnStack.ProcessStack(action_obj.action_stacks[0], confirm=True, live_add=action_obj.live_add)

        self.assertIs(this_result.return_status["fail"], False)
        self.assertEqual(this_result.return_status["action"], "No Pending Changes")
