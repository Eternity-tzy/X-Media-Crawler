import re
import sys

from .dom import MockDocument, QUICKJS_DOCUMENT

FUNCTION_PATTERN = re.compile(r'function [a-zA-Z]+\(\) ({.+})')
EQUAL_PATTERN = re.compile(r'(![a-zA-Z]{5}\|\|[a-zA-Z]{5})==([a-zA-Z]{5})')


def solve_ui_metrics(ui_metrics: str) -> str:
    match = FUNCTION_PATTERN.search(ui_metrics)
    if not match:
        raise ValueError('No function pattern found in ui_metrics input')
    inner_function = match.group(1)

    if sys.version_info >= (3, 15):
        import quickjs

        context = quickjs.Context()
        context.set_time_limit(5)
        context.set_memory_limit(32 * 1024 * 1024)
        context.eval(QUICKJS_DOCUMENT)
        context.eval('function main()' + inner_function)
        return context.eval(
            'const result = main();'
            'typeof result === "object" && result !== null ? JSON.stringify(result) : String(result);'
        )

    import js2py_

    # Replace '==' with '===' to ensure proper object comparison in js2py
    inner_function = EQUAL_PATTERN.sub(r'\1===\2', inner_function)
    context = js2py_.EvalJs()
    context.document = MockDocument()
    function = 'function main()' + inner_function
    context.eval(function)
    return str(context.main()).replace('\'', '"')
