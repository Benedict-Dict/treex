"""Parse and validate query parameters for desktop requests."""

from urllib.parse import parse_qsl

from treex.storage.index_reader import APIError, MAX_INTEGER


def query_parameters(query, allowed):
    try:
        pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True, max_num_fields=len(allowed))
    except ValueError as error:
        raise APIError(400, "invalid_query", "Invalid query string.") from error
    result = dict(pairs)
    if len(result) != len(pairs) or result.keys() - allowed:
        raise APIError(400, "invalid_query", "The query contains unknown or repeated parameters.")
    return result


def integer(params, name, *, default=None, minimum=0, maximum=MAX_INTEGER):
    value = params.get(name)
    if value is None and default is not None:
        return default
    if value and len(value) <= 19 and value.isascii() and value.isdecimal():
        number = int(value)
        if minimum <= number <= maximum:
            return number
    raise APIError(400, "invalid_parameter", f"Parameter {name} must be an integer from {minimum} to {maximum}.")
