from django import template
from risk_book.inherent_style import rendered_cells

register = template.Library()


@register.filter
def inherent_cells(rows, meta):
    return rendered_cells(rows, meta)
