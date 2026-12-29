from canon import Application, Worker


class FailedWorker(Worker):
    async def run(self) -> None:
        raise ValueError("background crash")


app = Application(FailedWorker)
