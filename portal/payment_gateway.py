"""Payment gateway adapter interface and active dummy/no-op implementation.

CATATAN PENTING (Fase 3.2):
Gateway yang aktif saat ini adalah ``DummyPaymentGateway`` (mode uji lokal / no-op).
Belum ada integrasi live ke Midtrans, Xendit, atau Stripe. Untuk memasang provider
live nanti, buat subclass ``PaymentGatewayAdapter`` dengan kontrak yang sama dan
daftarkan di ``resolve_gateway()``.
"""

from __future__ import annotations

import secrets
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CheckoutResult:
    provider: str
    is_dummy: bool
    reference_id: str
    external_subscription_id: str
    status: str  # e.g. "paid", "pending"
    amount_idr: int
    currency: str
    message: str


@dataclass(frozen=True)
class PaymentVerification:
    provider: str
    is_dummy: bool
    reference_id: str
    paid: bool
    status: str


@dataclass(frozen=True)
class CancelResult:
    provider: str
    is_dummy: bool
    external_subscription_id: str
    canceled: bool
    message: str


class PaymentGatewayAdapter(ABC):
    """Unified contract for billing providers (dummy now; Midtrans/Xendit/Stripe later)."""

    provider_name: str
    is_dummy: bool
    mode_notice: str

    @abstractmethod
    def create_checkout(
        self,
        *,
        user_id: str,
        email: str,
        plan: dict[str, Any],
        amount_idr: int,
        period_start: str,
        period_end: str,
    ) -> CheckoutResult:
        """Create and settle/initiate a plan checkout."""

    @abstractmethod
    def verify_payment(self, reference_id: str) -> PaymentVerification:
        """Verify payment status by gateway reference ID."""

    @abstractmethod
    def cancel_subscription(self, external_subscription_id: str) -> CancelResult:
        """Cancel a recurring subscription at the provider."""


class DummyPaymentGateway(PaymentGatewayAdapter):
    """Dummy/no-op payment adapter used until a live payment gateway is wired."""

    provider_name = "dummy"
    is_dummy = True
    mode_notice = (
        "Gateway aktif: Dummy (no-op lokal). Pembayaran disimulasikan tanpa "
        "Midtrans/Xendit/Stripe live."
    )

    def create_checkout(
        self,
        *,
        user_id: str,
        email: str,
        plan: dict[str, Any],
        amount_idr: int,
        period_start: str,
        period_end: str,
    ) -> CheckoutResult:
        ref = "pay_dummy_" + secrets.token_hex(6)
        sub_id = "sub_dummy_" + secrets.token_hex(6)
        return CheckoutResult(
            provider=self.provider_name,
            is_dummy=True,
            reference_id=ref,
            external_subscription_id=sub_id,
            status="paid",
            amount_idr=max(0, int(amount_idr)),
            currency="IDR",
            message=(
                f"Checkout dummy berhasil untuk paket {plan.get('name', plan.get('id', 'pro'))} "
                f"(tanpa transaksi live)."
            ),
        )

    def verify_payment(self, reference_id: str) -> PaymentVerification:
        return PaymentVerification(
            provider=self.provider_name,
            is_dummy=True,
            reference_id=str(reference_id),
            paid=True,
            status="paid",
        )

    def cancel_subscription(self, external_subscription_id: str) -> CancelResult:
        return CancelResult(
            provider=self.provider_name,
            is_dummy=True,
            external_subscription_id=str(external_subscription_id or ""),
            canceled=True,
            message="Langganan dijadwalkan berhenti pada akhir periode (dummy gateway).",
        )


def resolve_gateway(provider: str | None = None) -> PaymentGatewayAdapter:
    """Return the active payment gateway adapter (currently always DummyPaymentGateway)."""
    selected = (provider or "dummy").strip().lower()
    if selected in {"", "dummy", "noop"}:
        return DummyPaymentGateway()
    raise ValueError(
        f"Provider payment gateway '{selected}' belum diintegrasikan; hanya 'dummy' yang aktif saat ini."
    )
