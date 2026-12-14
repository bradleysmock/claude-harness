from harness import Spec

spec = Spec(
    id="invoice-total",
    description="Add invoice_total(invoice) returning the subtotal plus regional tax.",
    constraints=[
        "Compute tax with billing.tax.tax_for on Invoice.subtotal().",
        "Return Decimal quantized to cents.",
    ],
    acceptance_criteria=[
        "Returns subtotal plus tax_for(region, subtotal) for a known region.",
        "Raises ValueError naming the region when the region has no tax rate (KeyError from tax_for).",
        "Returns Decimal('0.00') for an invoice with no lines.",
    ],
    target_file="billing/totals.py",
    reference_files=["billing/tax.py", "billing/invoice.py"],
    language="python",
)
