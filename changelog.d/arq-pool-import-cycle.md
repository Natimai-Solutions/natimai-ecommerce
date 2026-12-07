### Changed

- Background jobs: the services that queue a job (e-mails, `tasks.enqueue`, AI writing) get their Redis pool from `app.core.arq_pool` instead of `app.core.arq_worker`. The worker imports every task module to register it, so importing it from a service closed one import cycle through all the tasks, and CodeQL flagged every new task. A test keeps `arq_worker` out of the services.
