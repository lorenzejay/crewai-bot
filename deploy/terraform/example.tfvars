# Copy to terraform.tfvars (gitignored) and edit.
bot_image   = "ghcr.io/YOUR_GITHUB_USER/crewai-bot:latest"
github_repo = "YOUR_GITHUB_USER/crewai-bot"
# If `gh api repos/YOUR_GITHUB_USER/crewai-bot/actions/oidc/customization/sub`
# shows use_immutable_subject: true, copy its sub_claim_prefix here:
# github_subject_prefix = "repo:YOUR_GITHUB_USER@123456/crewai-bot@7890123"
# domain    = "bot.example.com"   # optional; default is <ip>.sslip.io
# region    = "us-east-1"
