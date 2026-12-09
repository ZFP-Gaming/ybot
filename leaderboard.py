import discord


PAGE_SIZE = 10
PAGINATOR_TIMEOUT = 120


def ranking_badge(position):
    return {1: '🥇', 2: '🥈', 3: '🥉'}.get(position, '🏅')


def ranking_embed(title, lines):
    return discord.Embed(title=title, description='\n'.join(lines), color=0xffffff)


def total_pages(count):
    return max(1, (count + PAGE_SIZE - 1) // PAGE_SIZE)


class Paginator(discord.ui.View):
    """Paginador de Discord con botones reales que edita el mismo mensaje.

    Sólo el autor que pidió la lista puede usar los botones y, al
    expirar el timeout, los controles se retiran del mensaje.
    """

    def __init__(self, author, pages, page=1):
        super().__init__(timeout=PAGINATOR_TIMEOUT)
        self.author = author
        self.pages = pages
        self.page = page
        self.message = None
        self.first = discord.ui.Button(label='Primera', emoji='⏮️',
                                       style=discord.ButtonStyle.secondary)
        self.previous = discord.ui.Button(label='Anterior', emoji='⬅️',
                                         style=discord.ButtonStyle.secondary)
        self.next = discord.ui.Button(label='Siguiente', emoji='➡️',
                                     style=discord.ButtonStyle.secondary)
        self.last = discord.ui.Button(label='Última', emoji='⏭️',
                                     style=discord.ButtonStyle.secondary)
        self.first.callback = self._make_callback(lambda: 1)
        self.previous.callback = self._make_callback(lambda: self.page - 1)
        self.next.callback = self._make_callback(lambda: self.page + 1)
        self.last.callback = self._make_callback(lambda: len(self.pages))
        for button in (self.first, self.previous, self.next, self.last):
            self.add_item(button)
        self.refresh_buttons()

    def _make_callback(self, target):
        async def go(interaction):
            self.page = max(1, min(len(self.pages), target()))
            self.refresh_buttons()
            await interaction.response.edit_message(embed=self.pages[self.page - 1],
                                                    view=self)
        return go

    def refresh_buttons(self):
        self.first.disabled = self.previous.disabled = self.page <= 1
        self.next.disabled = self.last.disabled = self.page >= len(self.pages)

    async def interaction_check(self, interaction):
        if interaction.user.id != self.author.id:
            await interaction.response.send_message(
                'Sólo quien pidió la lista puede usar estos botones.',
                ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        if self.message is None:
            return
        try:
            await self.message.edit(view=None)
        except discord.HTTPException:
            pass


async def send_pages(ctx, pages, page=1):
    """Envía una lista de embeds ya creados con controles de paginación.

    Agrega el footer «Página N de M» a cada embed. En página única no
    agrega controles. Edita el mismo mensaje al navegar y retira los
    botones al expirar el timeout.
    """
    if not pages:
        await ctx.send('Todavía no hay nada que mostrar en esta lista.',
                       allowed_mentions=discord.AllowedMentions.none())
        return

    if page < 1 or page > len(pages):
        await ctx.send(f'Esa página no existe. Elige una entre 1 y {len(pages)}.',
                       allowed_mentions=discord.AllowedMentions.none())
        return

    for number, embed in enumerate(pages, 1):
        embed.set_footer(text=f'Página {number} de {len(pages)}')

    if len(pages) == 1:
        await ctx.send(embed=pages[page - 1],
                       allowed_mentions=discord.AllowedMentions.none())
        return

    view = Paginator(ctx.author, pages, page)
    view.message = await ctx.send(embed=pages[page - 1], view=view,
                                  allowed_mentions=discord.AllowedMentions.none())


async def send_ranking(ctx, title, lines, page=1):
    """Envía un ranking paginado a partir de líneas preformateadas."""
    if not lines:
        await send_pages(ctx, [])
        return

    pages = [ranking_embed(title, lines[start:start + PAGE_SIZE])
             for start in range(0, len(lines), PAGE_SIZE)]
    await send_pages(ctx, pages, page)
