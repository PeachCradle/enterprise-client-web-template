"""表单与输入校验。"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField
from wtforms import (
    BooleanField,
    DecimalField,
    IntegerField,
    PasswordField,
    SelectField,
    StringField,
    SubmitField,
    TextAreaField,
)
from wtforms.validators import DataRequired, Email, EqualTo, InputRequired, Length, NumberRange, Optional, ValidationError

PHONE_RE = re.compile(r"^1\d{10}$|^0\d{2,3}-?\d{7,8}$|^\d{7,15}$")


class CNDecimalField(DecimalField):
    """带中文解析错误提示的小数字段。"""

    def process_formdata(self, valuelist):
        if not valuelist:
            return
        raw = (valuelist[0] or "").strip()
        if raw == "":
            self.data = None
            return
        try:
            self.data = Decimal(raw)
        except (InvalidOperation, ValueError):
            self.data = None
            raise ValueError("请输入有效的金额数字。")


class CNIntegerField(IntegerField):
    """带中文解析错误提示的整数字段。"""

    def process_formdata(self, valuelist):
        if not valuelist:
            return
        raw = (valuelist[0] or "").strip()
        if raw == "":
            self.data = None
            return
        try:
            if not raw.lstrip("-").isascii() or not raw.lstrip("-").isdigit():
                raise ValueError("请输入有效的整数。")
            self.data = int(raw)
        except ValueError:
            self.data = None
            raise ValueError("请输入有效的整数。")


def validate_phone(_form, field):
    value = (field.data or "").strip()
    if not value:
        return
    if not PHONE_RE.match(value):
        raise ValidationError("请输入有效的手机号或座机号。")


class LoginForm(FlaskForm):
    email = StringField("邮箱", validators=[DataRequired("请输入邮箱。"), Email("邮箱格式不正确。")])
    password = PasswordField("密码", validators=[DataRequired("请输入密码。")])
    remember = BooleanField("记住我")
    submit = SubmitField("登录")


class RegisterForm(FlaskForm):
    name = StringField("姓名", validators=[DataRequired("请输入姓名。"), Length(min=2, max=40, message="姓名长度需在 2 到 40 个字符之间。")])
    email = StringField("邮箱", validators=[DataRequired("请输入邮箱。"), Email("邮箱格式不正确。")])
    phone = StringField("手机号", validators=[Optional(), validate_phone, Length(max=20, message="手机号不能超过 20 个字符。")])
    company = StringField("公司名称", validators=[Optional(), Length(max=80, message="公司名称不能超过 80 个字符。")])
    password = PasswordField("密码", validators=[DataRequired("请输入密码。"), Length(min=8, max=64, message="密码长度需在 8 到 64 位之间。")])
    confirm = PasswordField("确认密码", validators=[DataRequired("请再次输入密码。"), EqualTo("password", message="两次密码不一致。")])
    submit = SubmitField("注册")


class ProfileForm(FlaskForm):
    name = StringField("姓名", validators=[DataRequired("请输入姓名。"), Length(min=2, max=40, message="姓名长度需在 2 到 40 个字符之间。")])
    phone = StringField("手机号", validators=[Optional(), validate_phone, Length(max=20, message="手机号不能超过 20 个字符。")])
    company = StringField("公司名称", validators=[Optional(), Length(max=80, message="公司名称不能超过 80 个字符。")])
    address = StringField("默认收货地址", validators=[Optional(), Length(max=200, message="收货地址不能超过 200 个字符。")])
    submit = SubmitField("保存资料")


class PasswordForm(FlaskForm):
    current_password = PasswordField("当前密码", validators=[DataRequired("请输入当前密码。")])
    password = PasswordField("新密码", validators=[DataRequired("请输入新密码。"), Length(min=8, max=64, message="新密码长度需在 8 到 64 位之间。")])
    confirm = PasswordField("确认新密码", validators=[DataRequired("请再次输入新密码。"), EqualTo("password", message="两次密码不一致。")])
    submit = SubmitField("更新密码")


class CheckoutForm(FlaskForm):
    recipient_name = StringField("收货人", validators=[DataRequired("请输入收货人。"), Length(min=2, max=40, message="收货人长度需在 2 到 40 个字符之间。")])
    recipient_phone = StringField("联系电话", validators=[DataRequired("请输入联系电话。"), validate_phone, Length(max=20, message="联系电话不能超过 20 个字符。")])
    recipient_address = StringField("收货地址", validators=[DataRequired("请输入收货地址。"), Length(min=5, max=200, message="收货地址长度需在 5 到 200 个字符之间。")])
    notes = TextAreaField("订单备注", validators=[Optional(), Length(max=400, message="订单备注不能超过 400 个字符。")])
    submit = SubmitField("提交订单")


class CategoryForm(FlaskForm):
    name = StringField("分类名称", validators=[DataRequired("请输入分类名称。"), Length(min=1, max=40, message="分类名称不能超过 40 个字符。")])
    slug = StringField("标识", validators=[Optional(), Length(max=60, message="分类标识不能超过 60 个字符。")])
    description = StringField("说明", validators=[Optional(), Length(max=200, message="分类说明不能超过 200 个字符。")])
    sort_order = CNIntegerField("排序", validators=[Optional(), NumberRange(min=0, max=9999, message="排序值需在 0 到 9999 之间。")], default=0)
    is_active = BooleanField("启用", default=True)
    submit = SubmitField("保存")


class ProductForm(FlaskForm):
    name = StringField("商品名称", validators=[DataRequired("请输入商品名称。"), Length(min=1, max=80, message="商品名称不能超过 80 个字符。")])
    sku = StringField("SKU", validators=[DataRequired("请输入 SKU。"), Length(min=2, max=40, message="SKU 长度需在 2 到 40 个字符之间。")])
    category_id = SelectField("分类", coerce=int, validators=[DataRequired("请选择分类。")])
    price = CNDecimalField(
        "单价（元）",
        places=2,
        validators=[
            InputRequired("请输入单价。"),
            NumberRange(min=Decimal("0.01"), max=Decimal("999999"), message="单价需在 0.01 到 999999 元之间。"),
        ],
    )
    stock = CNIntegerField(
        "库存",
        validators=[
            InputRequired("请输入库存。"),
            NumberRange(min=0, max=999999, message="库存需在 0 到 999999 之间。"),
        ],
    )
    unit = StringField("单位", validators=[DataRequired("请输入计量单位。"), Length(max=8, message="单位不能超过 8 个字符。")], default="件")
    low_stock_threshold = CNIntegerField(
        "低库存阈值",
        validators=[
            InputRequired("请输入低库存阈值。"),
            NumberRange(min=0, max=99999, message="低库存阈值需在 0 到 99999 之间。"),
        ],
        default=8,
    )
    description = TextAreaField("商品描述", validators=[Optional(), Length(max=2000, message="商品描述不能超过 2000 个字符。")])
    image = FileField("商品图片", validators=[Optional(), FileAllowed(["png", "jpg", "jpeg", "webp", "gif"], "仅支持 png / jpg / jpeg / webp / gif 图片。")])
    is_on_shelf = BooleanField("上架销售", default=True)
    submit = SubmitField("保存")


class StockAdjustForm(FlaskForm):
    delta = CNIntegerField(
        "调整数量",
        validators=[
            InputRequired("请输入调整数量。"),
            NumberRange(min=-99999, max=99999, message="调整数量需在 -99999 到 99999 之间。"),
        ],
    )
    note = StringField("备注", validators=[Optional(), Length(max=200, message="备注不能超过 200 个字符。")])
    submit = SubmitField("确认调整")


class OrderStatusForm(FlaskForm):
    status = SelectField("目标状态", validators=[DataRequired("请选择目标状态。")])
    cancel_reason = StringField("取消原因", validators=[Optional(), Length(max=200, message="取消原因不能超过 200 个字符。")])
    submit = SubmitField("更新状态")


class InvoiceTitleForm(FlaskForm):
    title_type = SelectField("抬头类型", choices=[("company", "企业"), ("personal", "个人")], validators=[DataRequired("请选择抬头类型。")])
    title = StringField("发票抬头", validators=[DataRequired("请输入发票抬头。"), Length(min=2, max=80, message="发票抬头长度需在 2 到 80 个字符之间。")])
    tax_id = StringField("税号", validators=[Optional(), Length(max=32, message="税号不能超过 32 个字符。")])
    address = StringField("注册地址", validators=[Optional(), Length(max=200, message="注册地址不能超过 200 个字符。")])
    phone = StringField("电话", validators=[Optional(), Length(max=20, message="电话不能超过 20 个字符。")])
    bank_name = StringField("开户银行", validators=[Optional(), Length(max=80, message="开户银行不能超过 80 个字符。")])
    bank_account = StringField("银行账号", validators=[Optional(), Length(max=40, message="银行账号不能超过 40 个字符。")])
    is_default = BooleanField("设为默认抬头")
    submit = SubmitField("保存抬头")

    def validate_tax_id(self, field):
        if self.title_type.data == "company" and not (field.data or "").strip():
            raise ValidationError("企业抬头必须填写税号。")
        value = (field.data or "").strip()
        if value and not re.match(r"^[0-9A-Z]{15,20}$", value.upper()):
            raise ValidationError("税号格式不正确，请输入 15 到 20 位数字或大写字母。")


class InvoiceRequestForm(FlaskForm):
    title_id = SelectField("发票抬头", coerce=int, validators=[DataRequired("请选择发票抬头。")])
    submit = SubmitField("申请开票")


class InvoiceReviewForm(FlaskForm):
    reject_reason = StringField("驳回原因", validators=[Optional(), Length(max=200, message="驳回原因不能超过 200 个字符。")])
    submit = SubmitField("确认")


class RefundForm(FlaskForm):
    reason = StringField("退款原因", validators=[DataRequired("请填写退款原因。"), Length(min=2, max=200, message="退款原因长度需在 2 到 200 个字符之间。")])
    submit = SubmitField("确认退款")


class StaffForm(FlaskForm):
    name = StringField("姓名", validators=[DataRequired("请输入管理员姓名。"), Length(min=2, max=40, message="姓名长度需在 2 到 40 个字符之间。")])
    email = StringField("邮箱", validators=[DataRequired("请输入管理员邮箱。"), Email("邮箱格式不正确。")])
    password = PasswordField("密码", validators=[DataRequired("请输入初始密码。"), Length(min=8, max=64, message="密码长度需在 8 到 64 位之间。")])
    role = SelectField("角色", choices=[("admin", "运营管理员"), ("superadmin", "超级管理员")])
    submit = SubmitField("创建账号")
