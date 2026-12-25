"""Synthetic workflows for inspecting versioned graph definitions."""

from collections.abc import Callable

from business_graph import Field, FieldRef, Graph, InvalidInput, Node, NodeContext, NodeResult, Transition
from business_graph.fields import Data
from business_graph.graph import Guard


def _flag(value: object) -> bool:
    if not isinstance(value, bool):
        raise InvalidInput("Expected a boolean")
    return value


def _at_least(data: Data, field: FieldRef, minimum: int) -> bool:
    value = data[field]
    return isinstance(value, int) and value >= minimum


async def _continue(_: NodeContext) -> NodeResult:
    return NodeResult()


def _check(name: str, *reads: FieldRef) -> Node:
    return Node(name, _continue, reads, safe_to_recompute=True)


def _record(name: str, field: FieldRef, value: str, *, action: str | None = None) -> Node:
    async def record(_: NodeContext) -> NodeResult:
        return NodeResult({field: value})

    return Node(name, record, action=action, outputs=(field,), safe_to_recompute=True)


def _routes(
    source: str, reads: tuple[FieldRef, ...], choices: dict[str, Guard], *, otherwise: str,
) -> tuple[Transition, ...]:
    # The named conditions are mutually exclusive. The fallback covers every other case.
    def unmatched(data: Data) -> bool:
        return not any(guard(data) for guard in choices.values())

    branches = tuple(
        Transition(source, target, guard, reads) for target, guard in choices.items()
    )
    return (*branches, Transition(source, otherwise, unmatched, reads))


def _graph(
    inputs: dict[FieldRef, Callable[[object], object]], nodes: tuple[Node, ...], *transitions: Transition,
) -> Graph:
    fields = [Field(ref.key, normalize) for ref, normalize in inputs.items()]
    fields.extend(Field(ref.key, str) for node in nodes for ref in node.outputs if isinstance(ref, FieldRef))
    return Graph(initial=nodes[0].id, nodes=nodes, fields=tuple(fields),
                 input_fields=tuple(inputs), transitions=transitions)


def _refund() -> Graph:
    days = FieldRef("dias_desde_compra", "solicitud", "entrada")
    receipt = FieldRef("tiene_recibo", "solicitud", "entrada")
    amount = FieldRef("importe", "pago", "entrada")
    eligibility = FieldRef("elegibilidad", "solicitud", "resultado")

    async def verify(context: NodeContext) -> NodeResult:
        allowed = context.inputs[receipt] is True and not _at_least(context.inputs, days, 31)
        return NodeResult({eligibility: "admitida" if allowed else "fuera_de_politica"})

    return _graph(
        {days: int, receipt: _flag, amount: int},
        (
            Node("verificar_compra", verify, (days, receipt), outputs=(eligibility,), safe_to_recompute=True),
            _check("evaluar_importe", amount),
            _record("rechazar_solicitud", FieldRef("motivo_rechazo", "solicitud", "resultado"), "Fuera de política"),
            _record("revision_manual", FieldRef("decision_revision", "solicitud", "resultado"), "Aprobada",
                    action="aprobar_reembolso"),
            _record("reembolso_directo", FieldRef("orden_reembolso", "pago", "resultado"), "Emitida"),
            _record("notificar_reembolso", FieldRef("aviso", "solicitud", "resultado"), "Enviado"),
        ),
        *_routes("verificar_compra", (eligibility,), {
            "evaluar_importe": lambda data: data[eligibility] == "admitida",
        }, otherwise="rechazar_solicitud"),
        *_routes("evaluar_importe", (amount,), {
            "revision_manual": lambda data: _at_least(data, amount, 250),
        }, otherwise="reembolso_directo"),
        Transition("revision_manual", "notificar_reembolso"),
        Transition("reembolso_directo", "notificar_reembolso"),
    )


def _support() -> Graph:
    affected = FieldRef("usuarios_afectados", "incidencia", "entrada")
    outage = FieldRef("servicio_interrumpido", "incidencia", "entrada")
    return _graph(
        {affected: int, outage: _flag},
        (
            _check("clasificar_ticket", affected, outage),
            _record("activar_guardia", FieldRef("movilizacion", "equipo", "resultado"), "Activada"),
            _record("asignar_especialista", FieldRef("cola_tecnica", "equipo", "resultado"), "Operaciones"),
            _record("responder_consulta", FieldRef("guia_enviada", "incidencia", "resultado"), "Guía básica"),
            _check("actualizar_ticket"),
        ),
        *_routes("clasificar_ticket", (affected, outage), {
            "activar_guardia": lambda data: data[outage] is True,
            "asignar_especialista": lambda data: data[outage] is False and _at_least(data, affected, 10),
        }, otherwise="responder_consulta"),
        *(Transition(source, "actualizar_ticket")
          for source in ("activar_guardia", "asignar_especialista", "responder_consulta")),
    )


def _shipping() -> Graph:
    stock = FieldRef("unidades_disponibles", "almacen", "entrada")
    express = FieldRef("envio_urgente", "pedido", "entrada")
    return _graph(
        {stock: int, express: _flag},
        (
            _check("comprobar_stock", stock),
            _check("elegir_servicio", express),
            _record("pedir_reposicion", FieldRef("reserva", "almacen", "resultado"), "Pendiente"),
            _record("envio_expres", FieldRef("transportista_expres", "envio", "resultado"), "Exprés"),
            _record("envio_estandar", FieldRef("transportista_estandar", "envio", "resultado"), "Terrestre"),
            _check("emitir_seguimiento"),
        ),
        *_routes("comprobar_stock", (stock,), {
            "elegir_servicio": lambda data: _at_least(data, stock, 1),
        }, otherwise="pedir_reposicion"),
        *_routes("elegir_servicio", (express,), {
            "envio_expres": lambda data: data[express] is True,
        }, otherwise="envio_estandar"),
        Transition("envio_expres", "emitir_seguimiento"),
        Transition("envio_estandar", "emitir_seguimiento"),
    )


def _expenses() -> Graph:
    amount = FieldRef("importe_declarado", "gasto", "entrada")
    receipt = FieldRef("justificante_valido", "gasto", "entrada")
    return _graph(
        {amount: int, receipt: _flag},
        (
            _check("revisar_gasto", amount, receipt),
            _record("pedir_justificante", FieldRef("documentacion", "gasto", "resultado"), "Requerida"),
            _record("validar_por_finanzas", FieldRef("validacion_finanzas", "gasto", "resultado"), "Validado",
                    action="validar_gasto"),
            _record("aprobar_gasto_menor", FieldRef("contabilizacion", "gasto", "resultado"), "Contabilizado"),
        ),
        *_routes("revisar_gasto", (amount, receipt), {
            "pedir_justificante": lambda data: data[receipt] is False,
            "validar_por_finanzas": lambda data: data[receipt] is True and _at_least(data, amount, 100),
        }, otherwise="aprobar_gasto_menor"),
    )


def _access() -> Graph:
    external = FieldRef("es_colaborador_externo", "cuenta", "entrada")
    verified = FieldRef("identidad_verificada", "cuenta", "entrada")
    return _graph(
        {external: _flag, verified: _flag},
        (
            _check("verificar_identidad", verified),
            _check("determinar_perfil", external),
            _record("solicitar_verificacion", FieldRef("solicitud_identidad", "cuenta", "resultado"), "Enviada"),
            _record("conceder_acceso_temporal", FieldRef("acceso_temporal", "cuenta", "resultado"), "Concedido"),
            _record("activar_cuenta", FieldRef("acceso_interno", "cuenta", "resultado"), "Habilitado"),
        ),
        *_routes("verificar_identidad", (verified,), {
            "determinar_perfil": lambda data: data[verified] is True,
        }, otherwise="solicitar_verificacion"),
        *_routes("determinar_perfil", (external,), {
            "conceder_acceso_temporal": lambda data: data[external] is True,
        }, otherwise="activar_cuenta"),
    )


def _service_incident() -> Graph:
    restored = FieldRef("servicio_restaurado", "incidente", "entrada")
    minutes = FieldRef("minutos_interrupcion", "servicio", "entrada")
    return _graph(
        {restored: _flag, minutes: int},
        (
            _check("evaluar_interrupcion", restored),
            _record("escalar_incidente", FieldRef("equipo_respuesta", "incidente", "resultado"), "Guardia"),
            _check("revisar_duracion", minutes),
            _record("abrir_postmortem", FieldRef("postmortem", "incidente", "resultado"), "Asignado"),
            _record("cerrar_incidente", FieldRef("cierre", "incidente", "resultado"), "Registrado"),
        ),
        *_routes("evaluar_interrupcion", (restored,), {
            "revisar_duracion": lambda data: data[restored] is True,
        }, otherwise="escalar_incidente"),
        *_routes("revisar_duracion", (minutes,), {
            "abrir_postmortem": lambda data: _at_least(data, minutes, 30),
        }, otherwise="cerrar_incidente"),
    )


def _quality() -> Graph:
    failures = FieldRef("defectos_detectados", "lote", "entrada")
    return _graph(
        {failures: int},
        (
            _check("inspeccionar_lote", failures),
            _record("bloquear_lote", FieldRef("bloqueo", "lote", "resultado"), "Activado"),
            _record("seleccionar_muestras", FieldRef("muestreo", "lote", "resultado"), "Ampliado"),
            _record("liberar_lote", FieldRef("certificado", "lote", "resultado"), "Emitido"),
        ),
        *_routes("inspeccionar_lote", (failures,), {
            "bloquear_lote": lambda data: _at_least(data, failures, 20),
            "seleccionar_muestras": lambda data: _at_least(data, failures, 1) and not _at_least(data, failures, 20),
        }, otherwise="liberar_lote"),
    )


def _renewal() -> Graph:
    days = FieldRef("dias_hasta_vencimiento", "contrato", "entrada")
    auto = FieldRef("renovacion_automatica", "contrato", "entrada")
    return _graph(
        {days: int, auto: _flag},
        (
            _check("revisar_vencimiento", days),
            _record("programar_recordatorio", FieldRef("recordatorio", "contrato", "resultado"), "Programado"),
            _check("comprobar_renovacion", auto),
            _record("renovar_contrato", FieldRef("renovacion", "contrato", "resultado"), "Aplicada"),
            _record("solicitar_confirmacion", FieldRef("confirmacion", "contrato", "resultado"), "Solicitada"),
        ),
        *_routes("revisar_vencimiento", (days,), {
            "programar_recordatorio": lambda data: _at_least(data, days, 14),
        }, otherwise="comprobar_renovacion"),
        *_routes("comprobar_renovacion", (auto,), {
            "renovar_contrato": lambda data: data[auto] is True,
        }, otherwise="solicitar_confirmacion"),
    )


def _billing() -> Graph:
    paid = FieldRef("pago_registrado", "factura", "entrada")
    late = FieldRef("dias_de_retraso", "factura", "entrada")
    return _graph(
        {paid: _flag, late: int},
        (
            _check("conciliar_factura", paid),
            _record("enviar_recibo", FieldRef("recibo", "factura", "resultado"), "Enviado"),
            _check("evaluar_mora", late),
            _record("escalar_cobro", FieldRef("gestion_cobro", "factura", "resultado"), "Escalada"),
            _record("recordar_pago", FieldRef("aviso_pago", "factura", "resultado"), "Enviado"),
        ),
        *_routes("conciliar_factura", (paid,), {
            "enviar_recibo": lambda data: data[paid] is True,
        }, otherwise="evaluar_mora"),
        *_routes("evaluar_mora", (late,), {
            "escalar_cobro": lambda data: _at_least(data, late, 30),
        }, otherwise="recordar_pago"),
    )


def _publishing() -> Graph:
    ready = FieldRef("edicion_completa", "articulo", "entrada")
    approved = FieldRef("permiso_publicacion", "articulo", "entrada")
    return _graph(
        {ready: _flag, approved: _flag},
        (
            _check("revisar_articulo", ready, approved),
            _record("devolver_a_edicion", FieldRef("estado_edicion", "articulo", "resultado"), "Pendiente"),
            _record("solicitar_permiso", FieldRef("solicitud_permiso", "articulo", "resultado"), "Enviada"),
            _record("publicar_articulo", FieldRef("publicacion", "articulo", "resultado"), "Publicado",
                    action="confirmar_publicacion"),
            _check("archivar_version"),
        ),
        *_routes("revisar_articulo", (ready, approved), {
            "devolver_a_edicion": lambda data: data[ready] is False,
            "solicitar_permiso": lambda data: data[ready] is True and data[approved] is False,
        }, otherwise="publicar_articulo"),
        Transition("publicar_articulo", "archivar_version"),
    )


EXAMPLE_GRAPHS = {
    "reembolso-compras@1": _refund(),
    "soporte-tecnico@1": _support(),
    "envio-pedidos@1": _shipping(),
    "revision-gastos@1": _expenses(),
    "acceso-empleados@1": _access(),
    "incidencias-servicio@1": _service_incident(),
    "control-calidad@1": _quality(),
    "renovacion-contratos@1": _renewal(),
    "cobro-facturas@1": _billing(),
    "publicacion-contenido@1": _publishing(),
}
EXAMPLE_FIELDS = frozenset(
    ref for graph in EXAMPLE_GRAPHS.values()
    for ref in (*graph.input_fields, *(ref for node in graph.nodes.values() for ref in node.outputs))
    if isinstance(ref, FieldRef)
)
