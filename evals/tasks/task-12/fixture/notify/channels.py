from typing import Protocol


class DeliveryError(Exception):
    pass


class Channel(Protocol):
    name: str

    def send(self, recipient: str, message: str) -> None:
        """Deliver or raise DeliveryError."""


class EmailChannel:
    name = "email"

    def send(self, recipient: str, message: str) -> None:
        raise DeliveryError("smtp not configured")


class SmsChannel:
    name = "sms"

    def send(self, recipient: str, message: str) -> None:
        raise DeliveryError("sms gateway not configured")
