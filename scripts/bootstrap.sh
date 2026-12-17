#!/usr/bin/env bash
# One-time setup, run by you on your own computer after `az login` and `gh auth login`.
#
# It creates a resource group and an Entra application that GitHub Actions can sign in as
# WITHOUT a password (OpenID Connect), then stores the identifiers as repository variables.
# It creates nothing that costs money: the resources come later, from the Deploy workflow.
#
#   ./scripts/bootstrap.sh <github-owner/repo> [region]
set -euo pipefail

REPO=${1:?usage: bootstrap.sh owner/repo [region]}
REGION=${2:-swedencentral}
RG=rg-sable
APP=gh-sable-deploy

SUB=$(az account show --query id -o tsv)
TENANT=$(az account show --query tenantId -o tsv)
echo "Subscription: $(az account show --query name -o tsv) ($SUB)"
read -rp "Create resource group $RG in $REGION and app $APP here? [y/N] " ok
[[ $ok == [yY] ]] || exit 1

for p in Microsoft.Web Microsoft.Sql Microsoft.Storage Microsoft.EventGrid Microsoft.App \
         Microsoft.OperationalInsights Microsoft.Insights Microsoft.ManagedIdentity; do
  az provider register --namespace "$p" --output none
done
az group create --name "$RG" --location "$REGION" --output none

CLIENT=$(az ad app list --display-name "$APP" --query '[0].appId' -o tsv)
if [[ -z $CLIENT ]]; then
  CLIENT=$(az ad app create --display-name "$APP" --query appId -o tsv)
  az ad sp create --id "$CLIENT" --output none
  sleep 20 # the directory needs a moment
fi

# Only workflow runs of this repository's "azure" environment may sign in.
EXISTING=$(az ad app federated-credential list --id "$CLIENT" --query "[?name=='github'].name" -o tsv)
if [[ -z $EXISTING ]]; then
  az ad app federated-credential create --id "$CLIENT" --output none --parameters "{
    \"name\": \"github\",
    \"issuer\": \"https://token.actions.githubusercontent.com\",
    \"subject\": \"repo:$REPO:environment:azure\",
    \"audiences\": [\"api://AzureADTokenExchange\"]
  }"
fi

# Contributor creates resources; the RBAC role lets it give the function access to storage.
SCOPE=/subscriptions/$SUB/resourceGroups/$RG
for role in "Contributor" "Role Based Access Control Administrator"; do
  az role assignment create --assignee "$CLIENT" --role "$role" --scope "$SCOPE" --output none
done

ME=$(az ad signed-in-user show --query id -o tsv)
# You upload workbooks with your own account, so you need the data role on the lake.
az role assignment create --assignee "$ME" --role "Storage Blob Data Contributor" --scope "$SCOPE" --output none

gh api --method PUT "repos/$REPO/environments/azure" --silent
set_var() { gh variable set "$1" --repo "$REPO" --body "$2"; }
set_var AZURE_CLIENT_ID "$CLIENT"
set_var AZURE_TENANT_ID "$TENANT"
set_var AZURE_SUBSCRIPTION_ID "$SUB"
set_var AZURE_RESOURCE_GROUP "$RG"
set_var READER_OBJECT_ID "$ME"
echo "Done. Next: GitHub > Actions > Deploy > Run workflow."
