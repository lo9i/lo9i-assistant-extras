"""What the service layer refuses, in words the user or the model can act on."""


class ExpensesError(Exception):
    pass


class ValidationError(ExpensesError):
    pass


class NotFound(ExpensesError):
    pass


class Conflict(ExpensesError):
    pass
