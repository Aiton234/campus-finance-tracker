from django.contrib import admin

from .models import Category, CategoryLimit, ExchangeRate, MonthlyLimit, Transaction

admin.site.register([Category, CategoryLimit, ExchangeRate, MonthlyLimit, Transaction])
