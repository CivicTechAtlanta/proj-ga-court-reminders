from constructs import Construct
from aws_cdk import (
    CfnOutput,
    Duration,
    RemovalPolicy,
    SecretValue,
    Stack,
    aws_ec2,
    aws_rds,
    aws_secretsmanager,
)


class CourtAppDatabaseStack(Stack):
    """Persistent application data, separate from the reseeded court mock."""

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        vpc: aws_ec2.IVpc,
        local: bool = False,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)
        self.local = local
        self.engine = "postgres"
        self.database_name = "appdb"
        policy = RemovalPolicy.DESTROY if local else RemovalPolicy.RETAIN
        self.client_security_group = aws_ec2.SecurityGroup(
            self,
            "AppDatabaseClient",
            vpc=vpc,
            description="Members may connect to the application database",
        )
        self.client_security_group.apply_removal_policy(policy)
        database_group = aws_ec2.SecurityGroup(
            self,
            "AppDatabaseSecurityGroup",
            vpc=vpc,
            description="Private application Postgres instance",
        )
        database_group.apply_removal_policy(policy)
        subnet_group = aws_rds.SubnetGroup(
            self,
            "AppDatabaseSubnets",
            vpc=vpc,
            description="Isolated application database subnets",
            vpc_subnets=aws_ec2.SubnetSelection(
                subnet_type=aws_ec2.SubnetType.PRIVATE_ISOLATED
            ),
            removal_policy=policy,
        )
        if local:
            credentials = aws_rds.Credentials.from_password(
                "app", SecretValue.unsafe_plain_text("app")
            )
        else:
            self.credentials_secret = aws_rds.DatabaseSecret(
                self, "AppDatabaseCredentials", username="appadmin"
            )
            self.credentials_secret.apply_removal_policy(policy)
            credentials = aws_rds.Credentials.from_secret(self.credentials_secret)

        self.database = aws_rds.DatabaseInstance(
            self,
            "AppDatabase",
            instance_identifier=None if local else "courtbot-app-dev",
            engine=aws_rds.DatabaseInstanceEngine.postgres(
                version=aws_rds.PostgresEngineVersion.VER_16
            ),
            database_name=self.database_name,
            vpc=vpc,
            security_groups=[database_group],
            subnet_group=subnet_group,
            vpc_subnets=aws_ec2.SubnetSelection(
                subnet_type=aws_ec2.SubnetType.PRIVATE_ISOLATED
            ),
            instance_type=aws_ec2.InstanceType.of(
                aws_ec2.InstanceClass.T4G, aws_ec2.InstanceSize.MICRO
            ),
            credentials=credentials,
            allocated_storage=20,
            storage_encrypted=True,
            publicly_accessible=False,
            backup_retention=Duration.days(7),
            deletion_protection=not local,
            removal_policy=policy,
        )
        self.database.connections.allow_default_port_from(
            self.client_security_group, "Application database clients"
        )
        if not local:
            # Detaching the secret would remove its connection metadata.
            self.database.secret.apply_removal_policy(policy)
        if local:
            # Floci cannot resolve Secrets Manager dynamic references.
            self.credentials_secret = aws_secretsmanager.Secret(
                self,
                "AppDatabaseCredentials",
                secret_object_value={
                    "engine": SecretValue.unsafe_plain_text(self.engine),
                    "host": SecretValue.unsafe_plain_text(
                        self.database.db_instance_endpoint_address
                    ),
                    "port": SecretValue.unsafe_plain_text(
                        self.database.db_instance_endpoint_port
                    ),
                    "dbname": SecretValue.unsafe_plain_text(self.database_name),
                    "username": SecretValue.unsafe_plain_text("app"),
                    "password": SecretValue.unsafe_plain_text("app"),
                },
                removal_policy=policy,
            )
        CfnOutput(
            self,
            "AppDatabaseEndpoint",
            value=self.database.db_instance_endpoint_address,
        )
        CfnOutput(
            self, "AppDatabaseSecretName", value=self.credentials_secret.secret_name
        )
