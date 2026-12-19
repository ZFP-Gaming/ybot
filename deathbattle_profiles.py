import random


AKATSUKI_CLASS = 'Miembro de Akatsuki'
AKATSUKI_USER_ID = 295331863797563402
BATTLE_CLASSES = {
    'Guerrero': ('Golpe mortal', 'Torbellino', 'Ejecutar'),
    'Arquero': ('Disparo Arcano', 'Multidisparo', 'Disparo explosivo'),
    'Huaso': ('Lazo del rodeo', 'Espuelazo', 'Zapateo sísmico'),
    'Mago': ('Nova astral', 'Cometa de hielo', 'Pulso de maná'),
    'Ninja': ('Rasenshuriken', 'Raikiri', 'Ōkashō'),
    'Boxeador': ('Jab de izquierda', 'Gancho al hígado', 'Cruzado de derecha'),
    'Sniper': ('Disparo de precisión', 'Bala fantasma', 'Impacto lejano'),
    'Policía': ('Embestida de escudo', 'Golpe de bastón', 'Llave de arresto'),
    'Sacerdote': ('Castigo sagrado', 'Exorcismo', 'Columna de luz'),
    'Mitero': ('Asedio al Mazo Castillo', 'Talismán que nadie leyó', 'Oro prestado del mazo de la once'),
    'Pizzero': ('Disco de masa voladora', 'Latigazo de mozzarella', 'Piña sin consentimiento del chef'),
    "Cajero de Mc Donald's": ('McCombo agrandado', 'Lluvia de sobres de kétchup', 'Portazo del AutoMac'),
    'Joven promesa ya no tan joven': ('Gambeta del VHS de prueba', 'Chilena con kine incluido', 'Sprint del último ojeador'),
    'Tulamancer': ('Lazo de tula prensil', 'Tulazo telescópico', 'Rebote de corneta retráctil'),
    'Adulto Rata': ('Teclazo mecánico de madrugada', 'Ragequit antes de la reunión', 'Combo de papá con ping alto'),
    'Enano': ('Martillazo de bolsillo sin fondo', 'Avalancha de deuda en la taberna', 'Trenza de barba con contrapeso'),
    'Otaku': ('Arco de relleno infinito', 'Spoiler del último tomo', 'Golpe con nombre de tres episodios'),
    'Votante de Derecha': ('Manotazo invisible del mercado', 'Privatización del cuadrilátero', 'Combo en doce cuotas'),
    'Votante de Izquierda': ('Redistribución del combo', 'Asamblea para aprobar el golpe', 'Puñetazo con firma colectiva'),
    'Psicólogo': ('Silencio hasta que hables primero', 'Rebote de «¿y tú qué crees?»', 'Cierre de sesión en el clímax'),
    'Maestro Pokemon': ('Salpicadura con fe', 'Poké Ball al árbitro', 'Ataque rápido con lag'),
    'Mecánico': ('Llave de diez fantasma', 'Presupuesto sin IVA', 'Combo del «venía así, jefe»'),
    'Viejo loco': ('Diario del 87 enrollado', 'Guate del día del níspero', 'Historia sin fin de la micro antigua'),
    'Terraplanista': ('Frisbi terráqueo', 'Empujón al borde del mapa', 'PowerPoint de 400 láminas'),
    'Egirl': ('Destello de aro de luz', 'Zarpazo de audífonos con orejitas', 'Raid de corazones del chat'),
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


def grant_buff(collection, scope, user_id, *, nerf=False):
    """El último efecto reemplaza al opuesto en una sola escritura."""
    effect, opposite = ('nerf', 'buff') if nerf else ('buff', 'nerf')
    result = collection.update_one(
        {'_id': signature_key(scope, user_id)},
        {'$set': {effect: True}, '$unset': {opposite: ''}}, upsert=True)
    return result.upserted_id is not None or bool(result.modified_count)
