from django import template

register = template.Library()


@register.simple_tag
def accessible_widget(field):
    attrs = {}
    described = []
    if field.help_text:
        described.append(field.auto_id + "_helptext")
    if field.errors:
        attrs["aria-invalid"] = "true"
        described.append(field.auto_id + "_errors")
    if described:
        attrs["aria-describedby"] = " ".join(described)
    return field.as_widget(attrs=attrs)


@register.filter
def checkbox(field):
    return getattr(field.field.widget, "input_type", "") == "checkbox"
