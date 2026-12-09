import unittest

import discord

from leaderboard import Paginator, ranking_badge, ranking_embed, send_pages, send_ranking, total_pages


class FakeUser:
    def __init__(self, id):
        self.id = id


class FakeMessage:
    def __init__(self):
        self.edits = []

    async def edit(self, **kwargs):
        self.edits.append(kwargs)


class FakeResponse:
    def __init__(self):
        self.edits = []
        self.messages = []

    async def edit_message(self, **kwargs):
        self.edits.append(kwargs)

    async def send_message(self, content=None, **kwargs):
        self.messages.append((content, kwargs))


class FakeInteraction:
    def __init__(self, user):
        self.user = user
        self.response = FakeResponse()


class FakeCtx:
    def __init__(self, author):
        self.author = author
        self.sent = []

    async def send(self, content=None, **kwargs):
        if content is not None:
            kwargs['content'] = content
        self.sent.append(kwargs)
        return FakeMessage()


def button(view, label):
    return next(item for item in view.children if item.label == label)


def assert_no_mentions(test, kwargs):
    allowed = kwargs['allowed_mentions']
    test.assertFalse(allowed.everyone)
    test.assertFalse(allowed.users)
    test.assertFalse(allowed.roles)


class RankingBadgeTests(unittest.TestCase):
    def test_badges_por_posicion(self):
        self.assertEqual(ranking_badge(1), '🥇')
        self.assertEqual(ranking_badge(2), '🥈')
        self.assertEqual(ranking_badge(3), '🥉')
        self.assertEqual(ranking_badge(4), '🏅')


class PageMathTests(unittest.TestCase):
    def test_total_pages(self):
        self.assertEqual(total_pages(1), 1)
        self.assertEqual(total_pages(10), 1)
        self.assertEqual(total_pages(11), 2)
        self.assertEqual(total_pages(25), 3)


class SendRankingTests(unittest.IsolatedAsyncioTestCase):
    async def test_pagina_unica_envia_embed_sin_controles(self):
        ctx = FakeCtx(FakeUser(1))
        await send_ranking(ctx, 'Ranking de karma', [f'Usuario{i}' for i in range(1, 11)])
        self.assertEqual(len(ctx.sent), 1)
        kwargs = ctx.sent[0]
        self.assertNotIn('view', kwargs)
        self.assertEqual(kwargs['embed'].footer.text, 'Página 1 de 1')
        assert_no_mentions(self, kwargs)

    async def test_segunda_pagina_continua_sin_repetir_el_podio(self):
        ctx = FakeCtx(FakeUser(1))
        lines = [f'Usuario{i}' for i in range(1, 13)]
        await send_ranking(ctx, 'Ranking de karma', lines, page=2)
        kwargs = ctx.sent[0]
        self.assertEqual(kwargs['embed'].description.splitlines(), ['Usuario11', 'Usuario12'])
        self.assertEqual(kwargs['embed'].footer.text, 'Página 2 de 2')

    async def test_multiples_paginas_envian_cuatro_botones(self):
        ctx = FakeCtx(FakeUser(1))
        await send_ranking(ctx, 'Ranking de karma', [f'Usuario{i}' for i in range(1, 25)], page=1)
        self.assertEqual(len(ctx.sent), 1)
        kwargs = ctx.sent[0]
        view = kwargs['view']
        self.assertIsInstance(view, Paginator)
        self.assertEqual([item.label for item in view.children],
                         ['Primera', 'Anterior', 'Siguiente', 'Última'])
        self.assertTrue(button(view, 'Primera').disabled)
        self.assertTrue(button(view, 'Anterior').disabled)
        self.assertFalse(button(view, 'Siguiente').disabled)
        self.assertFalse(button(view, 'Última').disabled)
        self.assertEqual(kwargs['embed'].footer.text, 'Página 1 de 3')
        assert_no_mentions(self, kwargs)

    async def test_ultima_pagina_deshabilita_avance(self):
        ctx = FakeCtx(FakeUser(1))
        await send_ranking(ctx, 'Ranking de karma', [f'Usuario{i}' for i in range(1, 25)], page=3)
        view = ctx.sent[0]['view']
        self.assertFalse(button(view, 'Primera').disabled)
        self.assertFalse(button(view, 'Anterior').disabled)
        self.assertTrue(button(view, 'Siguiente').disabled)
        self.assertTrue(button(view, 'Última').disabled)
        self.assertEqual(ctx.sent[0]['embed'].footer.text, 'Página 3 de 3')

    async def test_boton_siguiente_edita_el_mismo_mensaje(self):
        author = FakeUser(1)
        ctx = FakeCtx(author)
        await send_ranking(ctx, 'Ranking de karma', [f'Usuario{i}' for i in range(1, 25)])
        view = ctx.sent[0]['view']
        interaction = FakeInteraction(author)
        await button(view, 'Siguiente').callback(interaction)
        self.assertEqual(len(interaction.response.edits), 1)
        edit = interaction.response.edits[0]
        self.assertIs(edit['view'], view)
        self.assertEqual(edit['embed'].footer.text, 'Página 2 de 3')
        self.assertFalse(button(view, 'Anterior').disabled)
        self.assertFalse(button(view, 'Última').disabled)

    async def test_boton_primera_salta_al_inicio(self):
        author = FakeUser(1)
        ctx = FakeCtx(author)
        await send_ranking(ctx, 'Ranking de karma', [f'Usuario{i}' for i in range(1, 25)], page=3)
        view = ctx.sent[0]['view']
        interaction = FakeInteraction(author)
        await button(view, 'Primera').callback(interaction)
        self.assertEqual(interaction.response.edits[0]['embed'].footer.text, 'Página 1 de 3')
        self.assertTrue(button(view, 'Primera').disabled)

    async def test_boton_ultima_salta_al_final(self):
        author = FakeUser(1)
        ctx = FakeCtx(author)
        await send_ranking(ctx, 'Ranking de karma', [f'Usuario{i}' for i in range(1, 25)])
        view = ctx.sent[0]['view']
        interaction = FakeInteraction(author)
        await button(view, 'Última').callback(interaction)
        self.assertEqual(interaction.response.edits[0]['embed'].footer.text, 'Página 3 de 3')
        self.assertTrue(button(view, 'Última').disabled)

    async def test_solo_el_autor_puede_usar_los_botones(self):
        author = FakeUser(1)
        ctx = FakeCtx(author)
        await send_ranking(ctx, 'Ranking de karma', [f'Usuario{i}' for i in range(1, 25)])
        view = ctx.sent[0]['view']

        intruder = FakeInteraction(FakeUser(2))
        self.assertFalse(await view.interaction_check(intruder))
        self.assertEqual(len(intruder.response.messages), 1)
        self.assertIn('quien pidió la lista', intruder.response.messages[0][0])

        owner = FakeInteraction(author)
        self.assertTrue(await view.interaction_check(owner))
        self.assertEqual(len(owner.response.messages), 0)

    async def test_timeout_retira_los_controles(self):
        author = FakeUser(1)
        ctx = FakeCtx(author)
        await send_ranking(ctx, 'Ranking de karma', [f'Usuario{i}' for i in range(1, 25)])
        view = ctx.sent[0]['view']
        self.assertIsNotNone(view.message)
        await view.on_timeout()
        self.assertEqual(view.message.edits, [{'view': None}])

    async def test_pagina_fuera_de_rango_envia_error_amigable(self):
        ctx = FakeCtx(FakeUser(1))
        lines = [f'Usuario{i}' for i in range(1, 25)]
        await send_ranking(ctx, 'Ranking de karma', lines, page=0)
        await send_ranking(ctx, 'Ranking de karma', lines, page=99)
        self.assertEqual(len(ctx.sent), 2)
        for kwargs in ctx.sent:
            self.assertNotIn('embed', kwargs)
            self.assertNotIn('view', kwargs)
            self.assertIn('Esa página no existe. Elige una entre 1 y 3.', kwargs['content'])
            assert_no_mentions(self, kwargs)

    async def test_lista_vacia_envia_error_amigable(self):
        ctx = FakeCtx(FakeUser(1))
        await send_ranking(ctx, 'Ranking de karma', [])
        self.assertEqual(len(ctx.sent), 1)
        self.assertIn('Todavía no hay nada', ctx.sent[0]['content'])
        assert_no_mentions(self, ctx.sent[0])


class SendPagesTests(unittest.IsolatedAsyncioTestCase):
    async def test_envia_embeds_ya_creados(self):
        ctx = FakeCtx(FakeUser(1))
        pages = [discord.Embed(title=f'Página {n}') for n in (1, 2)]
        await send_pages(ctx, pages, page=2)
        kwargs = ctx.sent[0]
        self.assertIs(kwargs['embed'], pages[1])
        self.assertIsInstance(kwargs['view'], Paginator)
        assert_no_mentions(self, kwargs)

    async def test_agrega_footer_a_embeds_genericos(self):
        ctx = FakeCtx(FakeUser(1))
        pages = [ranking_embed('Lista de sonidos', [f'- sonido{n}' for n in range(1, 21)]),
                 ranking_embed('Lista de sonidos', ['- sonido21'])]
        await send_pages(ctx, pages, page=1)
        self.assertEqual(ctx.sent[0]['embed'].footer.text, 'Página 1 de 2')
        self.assertEqual(pages[0].footer.text, 'Página 1 de 2')
        self.assertEqual(pages[1].footer.text, 'Página 2 de 2')

        author = FakeUser(1)
        view = ctx.sent[0]['view']
        interaction = FakeInteraction(author)
        await button(view, 'Última').callback(interaction)
        self.assertEqual(interaction.response.edits[0]['embed'].footer.text, 'Página 2 de 2')

    async def test_pagina_unica_agrega_footer_y_no_envia_controles(self):
        ctx = FakeCtx(FakeUser(1))
        pages = [discord.Embed(title='Única')]
        await send_pages(ctx, pages)
        kwargs = ctx.sent[0]
        self.assertNotIn('view', kwargs)
        self.assertIs(kwargs['embed'], pages[0])
        self.assertEqual(pages[0].footer.text, 'Página 1 de 1')
        assert_no_mentions(self, kwargs)

    async def test_pagina_fuera_de_rango_envia_error_amigable(self):
        ctx = FakeCtx(FakeUser(1))
        pages = [discord.Embed(title='Una'), discord.Embed(title='Dos')]
        await send_pages(ctx, pages, page=5)
        self.assertIn('Esa página no existe. Elige una entre 1 y 2.', ctx.sent[0]['content'])
        assert_no_mentions(self, ctx.sent[0])

    async def test_lista_vacia_envia_error_amigable(self):
        ctx = FakeCtx(FakeUser(1))
        await send_pages(ctx, [])
        self.assertIn('Todavía no hay nada que mostrar en esta lista.', ctx.sent[0]['content'])
        assert_no_mentions(self, ctx.sent[0])
