import discord


def ranking_badge(position):
    return {1: '🥇', 2: '🥈', 3: '🥉'}.get(position, '🏅')


def ranking_embed(title, lines):
    return discord.Embed(title=title, description='\n'.join(lines), color=0xffffff)


def karma_page(members, page, command):
    total = len(members)
    page_size = 10
    pages = (total + page_size - 1) // page_size
    if page < 1 or page > pages:
        raise ValueError(f'Esa página no existe. Elige una entre 1 y {pages}.')

    start = (page - 1) * page_size
    lines = []
    for position, member in enumerate(members[start:start + page_size], start + 1):
        badge = '💩' if position == total else ranking_badge(position)
        name = discord.utils.escape_markdown(member['name'], ignore_links=False)
        lines.append(f'{badge} {name}: {int(member["karma"]):3}')
    embed = ranking_embed('Ranking de karma', lines)
    footer = f'Página {page} de {pages}'
    if page < pages:
        footer += f' · Siguiente: {command} {page + 1}'
    embed.set_footer(text=footer)
    return embed
