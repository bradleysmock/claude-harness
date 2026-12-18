from dataclasses import dataclass, field


@dataclass
class User:
    email: str
    name: str


@dataclass
class UserStore:
    users: dict[str, User] = field(default_factory=dict)

    def get(self, email: str) -> User | None:
        return self.users.get(email)

    def add(self, user: User) -> None:
        self.users[user.email] = user
