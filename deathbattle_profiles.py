import random


BATTLE_CLASSES = {
    'Guerrero': ('Tajo del eclipse', 'Martillo del alba', 'Carga de hierro'),
    'Arquero': ('Flecha cometa', 'Lluvia de saetas', 'Disparo lunar'),
    'Huaso': ('Lazo del rodeo', 'Espuelazo', 'Zapateo sísmico'),
    'Mago': ('Nova astral', 'Cometa de hielo', 'Pulso de maná'),
}


def battle_scope(ctx):
    return f'guild:{ctx.guild.id}' if ctx.guild is not None else f'dm:{ctx.channel.id}'


def signature_key(scope, user_id):
    return f'{scope}:user:{user_id}'


def class_offer(key, revision, current):
    # Reabrir el selector no vuelve a sortear las opciones del mismo CV.
    candidates = [name for name in BATTLE_CLASSES if name != current]
    return random.Random(f'{key}:{revision}').sample(candidates, 3)
