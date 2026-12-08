from django.core.management.base import BaseCommand

from remit.telemetry.detector import fitted_detector
from remit.telemetry.grpc_server import create_server


class Command(BaseCommand):
    help = "Démarre le service protobuf de télémétrie."

    def add_arguments(self, parser):
        parser.add_argument("--listen", default="127.0.0.1:50051")

    def handle(self, *args, **options):
        fitted_detector()
        server, port = create_server(options["listen"])
        server.start()
        self.stdout.write(f"gRPC écoute sur {port}", ending="\n")
        try:
            server.wait_for_termination()
        except KeyboardInterrupt:
            server.stop(grace=4)
