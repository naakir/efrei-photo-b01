#!/usr/bin/env python3
"""Deploy/update the Photo Lab V3 CloudFormation stack (compute only).

Values come from the environment (GitHub environment variables/secret in CI):
  IMAGE_URI          ECR image URI pinned by digest (required)
  RUNTIME_ROLE_ARN   dedicated V3 runtime role ARN (required)
  LAB_ACCESS_TOKEN   application token, passed as a NoEcho parameter (required)
  STACK_NAME         default: photolab-v3-b01
  AWS_REGION         default: eu-north-1
  FUNCTION_NAME      default: efrei-photo-v3-b01
  PHOTO_BUCKET       default: efrei-photo-b01-demo (existing V1/V2 bucket)
  PHOTO_TABLE        default: efrei-photo-b01-demo (existing V1/V2 table)
  BEDROCK_MODEL_ID   default: eu.anthropic.claude-haiku-4-5-20251001-v1:0
  GROUP_ID           default: b01

The stack never creates/deletes S3, DynamoDB or ECR resources.
"""
import os
import sys
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent / "infra" / "aws-v3.yaml"


def required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        sys.exit(f"Missing required environment variable: {name}")
    return value


def main() -> int:
    import boto3
    from botocore.exceptions import ClientError

    region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or "eu-north-1"
    stack_name = os.getenv("STACK_NAME", "photolab-v3-b01")
    parameters = [
        {"ParameterKey": "ImageUri", "ParameterValue": required("IMAGE_URI")},
        {"ParameterKey": "RuntimeRoleArn", "ParameterValue": required("RUNTIME_ROLE_ARN")},
        {"ParameterKey": "LabAccessToken", "ParameterValue": required("LAB_ACCESS_TOKEN")},
        {"ParameterKey": "FunctionName", "ParameterValue": os.getenv("FUNCTION_NAME", "efrei-photo-v3-b01")},
        {"ParameterKey": "PhotoBucket", "ParameterValue": os.getenv("PHOTO_BUCKET", "efrei-photo-b01-demo")},
        {"ParameterKey": "PhotoTable", "ParameterValue": os.getenv("PHOTO_TABLE", "efrei-photo-b01-demo")},
        {
            "ParameterKey": "BedrockModelId",
            "ParameterValue": os.getenv(
                "BEDROCK_MODEL_ID", "eu.anthropic.claude-haiku-4-5-20251001-v1:0"
            ),
        },
        {"ParameterKey": "GroupId", "ParameterValue": os.getenv("GROUP_ID", "b01")},
    ]
    template_body = TEMPLATE.read_text(encoding="utf-8")
    cfn = boto3.client("cloudformation", region_name=region)

    exists = True
    try:
        cfn.describe_stacks(StackName=stack_name)
    except ClientError as exc:
        if "does not exist" in str(exc):
            exists = False
        else:
            raise

    if exists:
        print(f"Updating stack {stack_name} in {region} ...")
        try:
            cfn.update_stack(
                StackName=stack_name,
                TemplateBody=template_body,
                Parameters=parameters,
                Capabilities=["CAPABILITY_NAMED_IAM"],
            )
        except ClientError as exc:
            if "No updates are to be performed" in str(exc):
                print("No stack changes to perform.")
            else:
                raise
        else:
            cfn.get_waiter("stack_update_complete").wait(StackName=stack_name)
    else:
        print(f"Creating stack {stack_name} in {region} ...")
        cfn.create_stack(
            StackName=stack_name,
            TemplateBody=template_body,
            Parameters=parameters,
            Capabilities=["CAPABILITY_NAMED_IAM"],
            OnFailure="ROLLBACK",
            Tags=[
                {"Key": "course", "Value": "UE3.5"},
                {"Key": "group", "Value": os.getenv("GROUP_ID", "b01")},
                {"Key": "version", "Value": "v3"},
            ],
        )
        cfn.get_waiter("stack_create_complete").wait(StackName=stack_name)

    stack = cfn.describe_stacks(StackName=stack_name)["Stacks"][0]
    print(f"Stack status: {stack['StackStatus']}")
    outputs = {o["OutputKey"]: o["OutputValue"] for o in stack.get("Outputs", [])}
    for key in ("FunctionName", "Url", "FunctionArn"):
        if key in outputs:
            print(f"{key}: {outputs[key]}")
    github_output = os.getenv("GITHUB_OUTPUT")
    if github_output and "Url" in outputs:
        with open(github_output, "a", encoding="utf-8") as fh:
            fh.write(f"url={outputs['Url']}\n")
            fh.write(f"function_name={outputs.get('FunctionName', '')}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
