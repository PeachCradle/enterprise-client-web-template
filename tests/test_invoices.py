from app.models import Invoice, InvoiceTitle, Order, Product
from tests.conftest import login


def _paid_order(client):
    login(client, "li@chengxu.com", "User123!")
    product = Product.query.filter_by(sku="NOTE-1").first()
    client.post("/cart/add", data={"product_id": product.id, "quantity": 1})
    client.post(
        "/checkout",
        data={
            "recipient_name": "李明",
            "recipient_phone": "13912345678",
            "recipient_address": "上海市徐汇区漕溪北路 88 号",
        },
    )
    order = Order.query.first()
    client.post(f"/orders/{order.id}/pay", data={"provider": "visa"})
    from app.models import Payment

    payment = Payment.query.first()
    client.post(
        f"/pay/card/{payment.checkout_token}",
        data={"holder": "LI MING", "card_number": "4242424242424242", "exp": "12/30", "cvc": "123"},
    )
    return order


def test_invoice_request_issue_and_download(client):
    order = _paid_order(client)
    client.post(
        "/invoices/titles",
        data={
            "title_type": "company",
            "title": "澄明科技有限公司",
            "tax_id": "91310000MA1K0000X1",
            "is_default": "y",
        },
        follow_redirects=True,
    )
    title = InvoiceTitle.query.first()
    resp = client.post(f"/orders/{order.id}/invoice", data={"title_id": title.id}, follow_redirects=True)
    assert "开票申请已提交".encode() in resp.data
    invoice = Invoice.query.first()
    assert invoice.status == "pending"
    client.post("/logout")
    login(client, "admin@chengxu.com", "Admin123!", admin=True)
    client.post(f"/admin/invoices/{invoice.id}", data={"action": "issue"}, follow_redirects=True)
    invoice = Invoice.query.first()
    assert invoice.status == "issued"
    assert invoice.pdf_filename.endswith(".pdf")
    client.post("/admin/logout")
    login(client, "li@chengxu.com", "User123!")
    pdf = client.get(f"/invoices/{invoice.id}/download")
    assert pdf.status_code == 200
    assert pdf.data[:4] == b"%PDF"


def test_unpaid_order_cannot_request_invoice(client):
    login(client, "li@chengxu.com", "User123!")
    product = Product.query.filter_by(sku="NOTE-1").first()
    client.post("/cart/add", data={"product_id": product.id, "quantity": 1})
    client.post(
        "/checkout",
        data={
            "recipient_name": "李明",
            "recipient_phone": "13912345678",
            "recipient_address": "上海市徐汇区漕溪北路 88 号",
        },
    )
    order = Order.query.first()
    client.post(
        "/invoices/titles",
        data={"title_type": "personal", "title": "李明", "tax_id": ""},
    )
    title = InvoiceTitle.query.first()
    resp = client.post(f"/orders/{order.id}/invoice", data={"title_id": title.id}, follow_redirects=True)
    assert "仅已支付".encode() in resp.data
