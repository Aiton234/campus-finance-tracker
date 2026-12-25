from django.contrib import admin

from .models import Category, CategoryLimit, ExchangeRate, MerchantRule, MonthlyLimit, Preferences, RecurringPayment, Transaction

admin.site.register(
    [Category, CategoryLimit, ExchangeRate, MerchantRule, MonthlyLimit, Preferences, RecurringPayment, Transaction]
)
