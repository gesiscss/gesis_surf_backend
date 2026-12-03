<div align="center">
<table><tr><td bgcolor="white" style="padding: 20px;">
<img src="images/gesis.png" alt="GESIS" height="120">
</td></tr></table>

# GESIS Surf Backend

**A Django-based backend for GESIS Surf research services**

[![Python](https://img.shields.io/badge/python-3.12+-3670A0?style=for-the-badge&logo=python&logoColor=ffdd54)](https://www.python.org/)
[![Django](https://img.shields.io/badge/django-5.2-092E20?style=for-the-badge&logo=django&logoColor=white)](https://www.djangoproject.com/)
[![PostgreSQL](https://img.shields.io/badge/postgresql-16-316192?style=for-the-badge&logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![Docker](https://img.shields.io/badge/docker-ready-2496ED?style=for-the-badge&logo=docker&logoColor=white)](https://www.docker.com/)
[![License](https://img.shields.io/badge/license-MIT-green?style=for-the-badge)](LICENSE)

[Features](#-features) •
[Installation](#-installation) •
[Usage](#-usage) •
[API Documentation](#-api-documentation) •
[Contributing](#-contributing) •
[License](#-license)

</div>

---

## 📖 Overview

GESIS Surf Backend is the server-side component of GESIS Surf, designed to collect web browsing behavior data for social science research. Built with Django REST Framework, it provides a robust API for browser extension integration.

> 🔗 **Looking for the browser extension?** Check out [GESIS Surf Extension](https://github.com/gesiscss/gesis_surf_extension)

## ✨ Features

- 🔐 **Secure Authentication** - Token-based user authentication
- 📊 **Data Collection** - Track windows, tabs, domains, clicks, scrolls and HTMLs
- 🔄 **Real-time Processing** - Celery-powered async task queue
- 🔍 **Elasticsearch Integration** - Fast and scalable search capabilities
- 📈 **Monitoring** - ELK stack for logging and visualization
- 🐳 **Docker Ready** - Full containerized deployment

## 🏗️ Architecture

```
┌─────────────────┐     ┌─────────────────┐     ┌─────────────────┐
│  Browser Ext.   │────▶│   Django API    │────▶│   PostgreSQL    │
└─────────────────┘     └─────────────────┘     └─────────────────┘
                               │
                               ▼
                        ┌─────────────────┐
                        │  Celery/Redis   │
                        └─────────────────┘
                               │
                               ▼
                        ┌─────────────────┐
                        │  Elasticsearch  │
                        └─────────────────┘
```

## 📋 Requirements

- Python 3.12+
- Docker & Docker Compose
- PostgreSQL 16+
- Redis 7+
- Elasticsearch 7.x

## 🚀 Installation

### Using Docker (Recommended)

1. **Clone the repository**

   ```bash
   git clone https://github.com/gesiscss/gesis_surf_backend.git
   cd gesis_surf_backend
   ```

2. **Create environment file**

   ```bash
   cp .env.example .env
   # Edit .env with your configuration
   ```

3. **Build and start services**

   ```bash
   docker-compose up -d --build
   ```

4. **Run migrations**

   ```bash
   docker-compose run --rm app sh -c "python manage.py migrate"
   ```

5. **Create superuser**
   ```bash
   docker-compose run --rm app sh -c "python manage.py createsuperuser"
   ```

For `docker-compose.deploy.yaml`, the database volume defaults to
`<compose-project>_postgres-data`. To use an existing volume instead, set
`POSTGRES_DATA_VOLUME` to its exact name and `POSTGRES_DATA_VOLUME_EXTERNAL=true`
in `.env`. Compose will then require that volume to exist. Verify the volume name
before deployment; changing it does not migrate database data.

### Staging deployment automation

The staging deployment workflow is disabled unless the repository variable
`STAGING_DEPLOY_ENABLED` is exactly `true`. It runs only for pushes to `main`;
it does not deploy `dev` or production. The workflow waits for the `Checks`,
`CI - Staging (Main)`, and `pre-commit` push workflows to pass for the exact
commit, then requests approval through the `staging` GitHub environment.
GitHub records the deployment and its result in that environment.

Before enabling it, an organization administrator and server administrator
must:

1. Configure the `staging` GitHub environment with required reviewers and a
   deployment branch policy limited to `main`. Configure repository variables
   `STAGING_URL` and `STAGING_CHECKOUT` with the staging HTTPS URL and the
   absolute path to the existing server checkout.
2. Configure an organization runner group named `staging-deploy`, limited to
   this repository and the trusted `main` deployment workflow, and install a
   Linux runner in that group on the staging server. Confirm these restrictions
   are supported and effective in the organization's GitHub plan. GitHub warns
   against using self-hosted runners with public repositories; never expose
   this privileged runner to pull-request workflows. Docker access is privileged.
3. Confirm the runner account can access the existing checkout, its `.env`,
   Docker, and the official Git remote. Confirm it can connect to GitHub over
   HTTPS without an interactive VPN login.
4. Rehearse the procedure against an isolated stack, then verify the staging
   project and its live PostgreSQL and Elasticsearch volumes. Do not enable the
   variable or install the runner until the security and rollout setup is approved.

For each deployment, the reviewer must verify a restorable backup, review pending
migrations and Elasticsearch mapping compatibility, and approve the interruption.
The workflow does not create or validate backups. The deployment script refuses
a dirty checkout, a stale commit, or database volume mismatches; it builds images
and then stops the application services before starting them sequentially.
The existing startup script runs Django migrations in each application container.
It checks the API response and that a Celery worker answers, but these checks do not
prove complete data collection or snapshot processing.

Deployments may interrupt collection. If any step fails, the workflow reports
failure and does not automatically roll back the database or Elasticsearch.
The checkout is advanced before the candidate volume configuration is checked;
if that check fails, the old services remain running with the checkout at the
new commit.
Inspect the server and use the previously recorded image IDs and the reviewed
recovery plan. Never remove volumes as part of deployment or recovery.

### Local Development

1. **Clone the repository**

   ```bash
   git clone https://github.com/gesiscss/gesis_surf_backend.git
   cd gesis_surf_backend
   ```

2. **Install Poetry** (if not already installed)

   ```bash
   curl -sSL https://install.python-poetry.org | python3 -
   ```

3. **Install dependencies**

   ```bash
   poetry install
   ```

4. **Activate virtual environment**

   ```bash
   poetry shell
   ```

5. **Set up environment variables**
   ```bash
   cp .env.example .env
   # Edit .env with your configuration
   ```

### Useful Poetry Commands

| Command                            | Description                        |
| ---------------------------------- | ---------------------------------- |
| `poetry install`                   | Install all dependencies           |
| `poetry install --with dev`        | Install with dev dependencies      |
| `poetry add <package>`             | Add a new dependency               |
| `poetry add --group dev <package>` | Add a dev dependency               |
| `poetry update`                    | Update all dependencies            |
| `poetry shell`                     | Activate virtual environment       |
| `poetry run <command>`             | Run command in virtual environment |

## 💻 Usage

### Running the Application

```bash
# Start all services
docker-compose up -d

# View logs
docker-compose logs -f app

# Stop services
docker-compose down
```

### Common Commands

| Command                                                               | Description            |
| --------------------------------------------------------------------- | ---------------------- |
| `docker-compose run --rm app sh -c "python manage.py test"`           | Run all tests          |
| `docker-compose run --rm app sh -c "python manage.py test APP_NAME"`  | Run specific app tests |
| `docker-compose run --rm app sh -c "python manage.py makemigrations"` | Create migrations      |
| `docker-compose run --rm app sh -c "python manage.py migrate"`        | Apply migrations       |
| `docker-compose run --rm app sh -c "flake8"`                          | Run linting            |

### Access Points

| Service         | URL                             |
| --------------- | ------------------------------- |
| API             | http://localhost:8000/api/      |
| Admin           | http://localhost:8000/admin/    |
| API Docs        | http://localhost:8000/api/docs/ |
| Flower (Celery) | http://localhost:5555/          |
| Kibana          | http://localhost:5601/          |
| PgAdmin         | http://localhost:5050/          |

## 📚 API Documentation

Interactive API documentation is available via **drf-spectacular**:

- **Swagger UI**: `http://localhost:8000/api/docs/`
- **OpenAPI Schema**: `http://localhost:8000/api/schema/`

### Key Endpoints

| Endpoint           | Method    | Description        |
| ------------------ | --------- | ------------------ |
| `/api/user/`       | POST      | User registration  |
| `/api/user/token/` | POST      | Obtain auth token  |
| `/api/window/`     | GET, POST | Window management  |
| `/api/tab/`        | GET, POST | Tab tracking       |
| `/api/domain/`     | GET       | Domain information |
| `/api/clicks/`     | POST      | Click events       |
| `/api/scrolls/`    | POST      | Scroll events      |

## 🗃️ Database Design

### Entity Relationship Diagram

![ERD GESIS](./images/entity_relationship_diagram.png)

### Key Relationships

| Relationship  | Type         | Description                         |
| ------------- | ------------ | ----------------------------------- |
| User ↔ Wave   | Many-to-Many | Users participate in research waves |
| User → Window | One-to-Many  | Users have multiple browser windows |
| Window → Tab  | One-to-Many  | Windows contain multiple tabs       |
| Tab → Domain  | Many-to-One  | Tabs belong to domains              |
| Tab → Click   | One-to-Many  | Tabs record click events            |
| Tab → Scroll  | One-to-Many  | Tabs record scroll events           |

## 🧪 Testing

```bash
# Run all tests
docker-compose run --rm app sh -c "python manage.py test"

# Run with coverage
docker-compose run --rm app sh -c "coverage run manage.py test && coverage report"

# Run specific test
docker-compose run --rm app sh -c "python manage.py test core.tests.test_models"
```

## 🤝 Contributing

We welcome contributions! Please see our **[Contributing Guide](CONTRIBUTING.md)** for detailed information on:

- 🌿 **Branching Strategy** - `dev` → `main` → `prod` workflow
- 📝 **Commit Conventions** - Using Commitizen with Conventional Commits
- 🔍 **Code Quality** - Pre-commit hooks, linting, and formatting
- 🔀 **Pull Request Process** - Guidelines and review workflow

### Quick Start

1. **Fork the repository**
2. **Create a feature branch** from `dev`
   ```bash
   git checkout dev && git pull origin dev
   git checkout -b feature/amazing-feature
   ```
3. **Install pre-commit hooks**
   ```bash
   poetry install
   poetry run pre-commit install
   ```
4. **Commit using Commitizen**
   ```bash
   git add .
   poetry run cz commit
   ```
5. **Push and open a Pull Request** targeting `dev`

## 📄 License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## 📝 Citing

If you use this software in your research, please cite:

```bibtex
@article{ramirez2026gesis,
  title = {GESIS Surf: An Open-Source Infrastructure for Privacy-Preserving Web Browsing Data Collection},
  author = {Ramirez Munoz, Mario Alberto and Mangold, Frank and Stier, Sebastian},
  journal = {SoftwareX},
  volume = {XX},
  pages = {XXXXXX},
  year = {2026},
  publisher = {Elsevier},
  doi = {10.1016/j.softx.2026.xxxxxx}
}
```

See [CITATION.cff](CITATION.cff) for more citation formats.

## 👥 Authors

- **Mario Ramirez** - _Lead Research Software Engineer_ - [@geomario](https://github.com/geomario) [GESIS](https://www.gesis.org/en/institute/about-us/staff/person/mario.ramirez)
- **Fernando Guzman** - _Software Architect Consultant_ - [LinkedIn](https://www.linkedin.com/in/fernando-guzman-9262801b/)
- **Frank Mangold** - _Senior Researcher_ - [GESIS](https://www.gesis.org/institut/ueber-uns/mitarbeitendenverzeichnis/person/Frank.Mangold)
- **Sebastian Stier** - _Scientific Director_ - [@sebstier](https://github.com/sebstier) [GESIS](https://www.gesis.org/en/institute/about-us/staff/person/sebastian.stier)

## 🙏 Institutional Affiliation

- [GESIS - Leibniz Institute for the Social Sciences](https://www.gesis.org/en/home)
- [Computational Social Science Department](https://www.gesis.org/en/institute/about-us/departments/computational-social-science)

## 📧 Contact

Questions or feedback? Reach out!

- **Email**: mario.ramirez@gesis.org
- **GitHub Issues**: [Create an issue](https://github.com/gesiscss/gesis_surf_backend/issues)

---

<div align="center">
Made with ❤️ at GESIS
</div>
