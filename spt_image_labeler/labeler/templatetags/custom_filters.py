# custom_filters.py
from django import template

register = template.Library()

@register.filter(name='split')
def split(value, arg='_'):
    """Split the value by the given argument"""
    return value.split(arg)