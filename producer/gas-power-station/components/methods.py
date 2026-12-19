"""Methods of the gas power station's components.

A method node is created with the address space; its callback is linked
once the component object exists.
"""

from __future__ import annotations

from asyncua import Node, ua


async def add_method(parent: Node, ns: int, node_id: str, argument_name: str) -> Node:
    """Add a method taking one Double, without its callback."""
    name = node_id.rsplit(".", 1)[-1]
    method = await parent.add_method(
        ua.NodeId(node_id, ns), ua.QualifiedName(name, ns), None
    )
    argument = ua.Argument()
    argument.Name = argument_name
    argument.DataType = ua.NodeId(ua.ObjectIds.Double)
    argument.ValueRank = ua.ValueRank.Scalar
    argument.ArrayDimensions = []
    input_arguments = await method.add_property(
        ua.NodeId(f"{node_id}.InputArguments", ns),
        ua.QualifiedName("InputArguments", 0),
        [argument],
        varianttype=ua.VariantType.ExtensionObject,
        datatype=ua.ObjectIds.Argument,
    )
    await input_arguments.set_modelling_rule(True)
    return method


def double_argument(arguments: tuple[ua.Variant, ...]) -> float | None:
    """The method's only argument, or None if it is not exactly one Double."""
    if (
        len(arguments) != 1
        or not isinstance(arguments[0], ua.Variant)
        or arguments[0].VariantType != ua.VariantType.Double
    ):
        return None
    return arguments[0].Value


GOOD = ua.StatusCode(ua.StatusCodes.Good)
BAD_ARGUMENT = ua.StatusCode(ua.StatusCodes.BadInvalidArgument)
BAD_RANGE = ua.StatusCode(ua.StatusCodes.BadOutOfRange)
