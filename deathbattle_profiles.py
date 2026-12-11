import random


AKATSUKI_CLASS = 'Miembro de Akatsuki'
AKATSUKI_USER_ID = 295331863797563402
BATTLE_CLASSES = {
    'Guerrero': ('Golpe mortal', 'Torbellino', 'Ejecutar'),
    'Arquero': ('Disparo Arcano', 'Multidisparo', 'Disparo explosivo'),
    'Huaso': ('Lazo del rodeo', 'Espuelazo', 'Zapateo sísmico'),
    'Mago': ('Nova astral', 'Cometa de hielo', 'Pulso de maná'),
    'Ninja': ('Rasenshuriken', 'Raikiri', 'Ōkashō'),
    AKATSUKI_CLASS: ('Tsukuyomi', 'Amaterasu', 'Yasaka no Magatama'),
}


def battle_scope(ctx):
    return f'guild:{ctx.guild.id}' if ctx.guild is not None else f'dm:{ctx.channel.id}'


def signature_key(scope, user_id):
    return f'{scope}:user:{user_id}'


def available_classes(user_id):
    return tuple(name for name in BATTLE_CLASSES if name != AKATSUKI_CLASS or user_id == AKATSUKI_USER_ID)


def equipped_class(user_id, stored):
    if stored == 'Ninja Akatsuki':  # Nombre guardado antes del cambio.
        stored = AKATSUKI_CLASS
    return stored if stored in available_classes(user_id) else None


def class_offer(key, revision, current, *, user_id):
    # Reabrir el selector no vuelve a sortear las opciones del mismo CV.
    candidates = [name for name in available_classes(user_id) if name != current]
    return random.Random(f'{key}:{revision}').sample(candidates, 3)
