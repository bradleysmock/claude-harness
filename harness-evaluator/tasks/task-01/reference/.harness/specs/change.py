from harness import Spec

spec = Spec(
    id="register-user",
    description="Add register_user(store, email, name) that stores a new User keyed by its normalised email and refuses an email already registered in any letter case.",
    constraints=[
        "Normalise with accounts.validators.normalize_email before lookup and storage.",
        "Store users through UserStore.add; look up with UserStore.get.",
    ],
    acceptance_criteria=[
        "Returns the new User when the normalised email is not registered.",
        "Raises ValueError when the email is already registered, even if its letter case differs.",
        "Raises ValueError for an invalid email address without storing anything.",
    ],
    target_file="accounts/registration.py",
    reference_files=["accounts/validators.py", "accounts/store.py"],
    language="python",
)
