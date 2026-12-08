import re


# Sólo al comienzo de una palabra: no tocar correos, URLs ni menciones <@id>.
USER_TAG = re.compile(r'(?:^|(?<=[\s(¿¡]))@([\w.]+)')


def resolve_user_mentions(message, members):
    if not USER_TAG.search(message):
        return message

    by_name = {}
    for member in members:
        name = member.name.casefold()
        # No elegir a ciegas si dos cuentas antiguas comparten nombre.
        by_name[name] = member.mention if name not in by_name else None

    def replace(match):
        tag = match[1].casefold()
        # Un punto puede pertenecer al nombre o cerrar la frase.
        name = tag if tag in by_name else tag.rstrip('.')
        mention = by_name.get(name)
        if not mention or name in ('everyone', 'here'):
            return match[0]
        return mention + tag[len(name):]

    return USER_TAG.sub(replace, message)
